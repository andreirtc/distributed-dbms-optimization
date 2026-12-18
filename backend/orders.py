from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
from hmac import compare_digest
import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, RowMapping

from schema.models import Branch, BranchStock, OrderItem, PickupOrder, Product, pickup_order_timestamps

from .auth import (
    SESSION_COOKIE, clear_session_cookie, require_private_transport, require_storefront_origin, session_user,
    token_digest,
)
from .database import database


router = APIRouter(prefix="/api/v1", tags=["storefront"])
products = Product.__table__
branches = Branch.__table__
stock = BranchStock.__table__
orders = PickupOrder.__table__
items = OrderItem.__table__
SLOTS = {
    "asap": (0, "As soon as ready", "Next available"),
    "30m": (30, "In 30 minutes", "30 minutes"),
    "60m": (60, "In 60 minutes", "60 minutes"),
}

ChoiceIndex = Annotated[int, Field(strict=True, ge=0)]
ChoiceList = Annotated[list[ChoiceIndex], Field(max_length=32)]


class CartLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: Annotated[str, Field(min_length=1, max_length=100)]
    quantity: Annotated[int, Field(strict=True, ge=1, le=12)]
    options: Annotated[dict[str, ChoiceIndex | ChoiceList], Field(max_length=32)]


class Checkout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: UUID
    branch: Annotated[str, Field(min_length=1, max_length=80)]
    slot: Literal["asap", "30m", "60m"]
    items: Annotated[list[CartLine], Field(min_length=1, max_length=25)]


@router.get("/catalog")
def catalog(request: Request):
    with database(request, read_only=True).connect() as conn:
        menu = conn.execute(select(products).order_by(products.c.position)).mappings()
        result = [
            {
                **row["presentation"], "id": row["product_slug"], "name": row["name"],
                "category": row["category"], "price_cents": row["price_cents"], "options": row["options_json"]
            }
            for row in menu
        ]
        branch_list = conn.execute(select(
            branches.c.branch_code.label("code"), branches.c.name
        ).order_by(branches.c.position)).mappings()
        return {
            "products": result,
            "branches": [dict(row) for row in branch_list],
            "pickup_slots": [
                {"code": code, "label": label, "short_label": short}
                for code, (_, label, short) in SLOTS.items()
            ],
        }


def _choice_pair(group, index):
    if type(index) is not int or not 0 <= index < len(group["values"]):
        raise HTTPException(422, "Choose an available customization option.")
    return group["values"][index]


def price_lines(cart: list[CartLine], menu: dict[str, RowMapping]) -> list[dict]:
    lines = []
    for line in cart:
        product = menu.get(line.product_id)
        if product is None:
            raise HTTPException(422, "A product in your cart is no longer available.")
        groups = product["options_json"]
        required = set(groups)
        if "temperature" in groups and "temperature" in line.options:
            temperature, _ = _choice_pair(groups["temperature"], line.options["temperature"])
            if temperature.casefold() == "hot":
                required.discard("ice")
        if set(line.options) != required:
            raise HTTPException(422, "Review the customization options for this product.")
        price = product["price_cents"]
        selected = {}
        for code, choice in line.options.items():
            group = groups[code]
            multi = group["multi"]
            if isinstance(choice, list) != multi:
                raise HTTPException(422, "Use the selection format for this option group.")
            indices = choice if multi else [choice]
            if len(indices) != len(set(indices)):
                raise HTTPException(422, "Choose each option at most once.")
            options = [_choice_pair(group, index) for index in indices]
            price += sum(surcharge for _, surcharge in options)
            selected[code] = [label for label, _ in options] if multi else options[0][0]
        lines.append({
            "product_slug": line.product_id, "product_name": product["name"], "quantity": line.quantity,
            "unit_price_cents": price, "selected_options": selected,
        })
    return lines


def _receipt_query():
    return select(orders, branches.c.name.label("branch")).join(
        branches, branches.c.branch_code == orders.c.branch_code
    )


def _find_order(conn: Connection, ref: UUID) -> RowMapping | None:
    return conn.execute(_receipt_query().where(orders.c.order_id == ref)).mappings().one_or_none()


def _receipts(conn: Connection, rows: list[RowMapping]) -> list[dict]:
    if not rows:
        return []
    lines_by_order = defaultdict(list)
    lines = conn.execute(select(
        items.c.order_id, items.c.product_slug.label("product_id"), items.c.product_name.label("name"),
        items.c.quantity, items.c.unit_price_cents, items.c.selected_options,
    ).where(items.c.order_id.in_([row["order_id"] for row in rows])).order_by(
        items.c.order_id, items.c.line_number,
    )).mappings()
    for line in lines:
        entry = dict(line)
        lines_by_order[entry.pop("order_id")].append(entry)
    return [
        {**{key: row[key] for key in ("order_id", "branch", "pickup_at", "total_cents")},
         "items": lines_by_order[row["order_id"]]}
        for row in rows
    ]


def _authorize(row: RowMapping | None, user_id: UUID | None, guest_digest: str | None) -> None:
    if row is not None:
        if row["user_id"] is not None:
            if row["user_id"] == user_id:
                return
        elif guest_digest and row["guest_receipt_token_hash"] and compare_digest(
            guest_digest, row["guest_receipt_token_hash"]
        ):
            return
    raise HTTPException(404, "Pickup order not found.")


def _retry(conn, row, user_id, guest_digest, request_hash):
    _authorize(row, user_id, guest_digest)
    if not compare_digest(row["request_hash"], request_hash):
        raise HTTPException(409, "That order reference already belongs to a different order.")
    return _receipts(conn, [row])[0]


def _lock_and_deduct(conn: Connection, branch: str, lines: list[dict]) -> None:
    needed = Counter()
    for line in lines:
        needed[line["product_slug"]] += line["quantity"]
    stock_rows = conn.execute(select(stock.c.product_slug, stock.c.quantity).where(
        stock.c.branch_code == branch, stock.c.product_slug.in_(needed)
    ).order_by(stock.c.product_slug).with_for_update())
    locked = {slug: quantity for slug, quantity in stock_rows}
    for slug, quantity in sorted(needed.items()):
        if locked.get(slug, 0) < quantity:
            raise HTTPException(409, f"Insufficient stock for {slug}.")
        conn.execute(update(stock).where(
            stock.c.branch_code == branch, stock.c.product_slug == slug
        ).values(quantity=stock.c.quantity - quantity))


@router.post("/orders", dependencies=[Depends(require_storefront_origin)])
def create_order(payload: Checkout, request: Request):
    canonical = json.dumps(payload.model_dump(exclude={"order_id"}), sort_keys=True, separators=(",", ":"))
    request_hash = sha256(canonical.encode("utf-8")).hexdigest()
    guest_digest = token_digest(request.headers.get("X-Guest-Receipt-Token"))
    with database(request).begin() as conn:
        user_id = session_user(conn, request)
        if user_id is None and SESSION_COOKIE in request.cookies:
            response = JSONResponse({"detail": "Sign in again before placing this order."}, status_code=401)
            clear_session_cookie(request, response)
            return response

        conn.execute(text("SET LOCAL lock_timeout = '2s'"))
        # Serialize retries of the same UUID before reading the receipt or pricing a new order.
        conn.execute(text(
            "SELECT pg_advisory_xact_lock(hashtextextended(CAST(:order_id AS text), 0))"
        ), {"order_id": payload.order_id})
        existing = _find_order(conn, payload.order_id)
        if existing is not None:
            return _retry(conn, existing, user_id, guest_digest, request_hash)
        if user_id is None and guest_digest is None:
            raise HTTPException(422, "A guest receipt token is required for guest checkout.")
        if conn.scalar(select(branches.c.branch_code).where(branches.c.branch_code == payload.branch)) is None:
            raise HTTPException(422, "Choose an available pickup branch.")
        created_at, pickup_at = pickup_order_timestamps(SLOTS[payload.slot][0])

        product_ids = {line.product_id for line in payload.items}
        menu = {
            row["product_slug"]: row for row in conn.execute(
                select(products).where(products.c.product_slug.in_(product_ids))
            ).mappings()
        }
        lines = price_lines(payload.items, menu)
        total = sum(line["unit_price_cents"] * line["quantity"] for line in lines)

        # Save the final total on the append-only order. Keep the UUID constraint as a backstop
        # if another writer inserts the same UUID without taking the application's advisory lock.
        inserted = conn.scalar(pg_insert(orders).values(
            order_id=payload.order_id, user_id=user_id,
            guest_receipt_token_hash=guest_digest if user_id is None else None,
            branch_code=payload.branch, request_hash=request_hash, created_at=created_at,
            pickup_at=pickup_at, total_cents=total,
        ).on_conflict_do_nothing(index_elements=[orders.c.order_id]).returning(orders.c.order_id))
        if inserted is None:
            return _retry(conn, _find_order(conn, payload.order_id), user_id, guest_digest, request_hash)

        _lock_and_deduct(conn, payload.branch, lines)
        conn.execute(insert(items), [
            {**line, "order_id": inserted, "line_number": index}
            for index, line in enumerate(lines, start=1)
        ])
        return _receipts(conn, [_find_order(conn, inserted)])[0]


@router.get("/orders/{order_id}", dependencies=[Depends(require_private_transport)])
def get_receipt(order_id: UUID, request: Request):
    with database(request).connect() as conn:
        row = _find_order(conn, order_id)
        _authorize(row, session_user(conn, request), token_digest(request.headers.get("X-Guest-Receipt-Token")))
        return _receipts(conn, [row])[0]


def encode_cursor(row: RowMapping) -> str:
    value = json.dumps([row["created_at"].isoformat(), str(row["order_id"])])
    return urlsafe_b64encode(value.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        timestamp, order_id = json.loads(urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        created = datetime.fromisoformat(timestamp)
        if created.utcoffset() is None:
            raise ValueError
        return created, UUID(order_id)
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, "Invalid order history cursor.") from None


@router.get("/me/orders", dependencies=[Depends(require_private_transport)])
def my_orders(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(min_length=1, max_length=180)] = None,
):
    with database(request).connect() as conn:
        user_id = session_user(conn, request)
        if user_id is None:
            raise HTTPException(401, "Sign in to view your orders.")
        query = _receipt_query().where(orders.c.user_id == user_id)
        if cursor is not None:
            query = query.where(tuple_(orders.c.created_at, orders.c.order_id) < decode_cursor(cursor))
        rows = conn.execute(query.order_by(
            orders.c.created_at.desc(), orders.c.order_id.desc()
        ).limit(limit + 1)).mappings().all()
        page = list(rows[:limit])
        return {
            "orders": _receipts(conn, page),
            "next_cursor": encode_cursor(page[-1]) if len(rows) > limit else None,
        }

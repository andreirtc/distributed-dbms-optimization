import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from checkout import CheckoutError, price_items
from db import PICKUP_MINUTES, branches, connect, load_menu

app = FastAPI(title="kro. local pickup")
SITE = Path(__file__).resolve().parent / "site" / "index.html"
PICKUP_SLOTS = [
    {"code": "asap", "label": "As soon as ready", "short_label": "Next available"},
    {"code": "30m", "label": "In 30 minutes", "short_label": "30 minutes"},
    {"code": "60m", "label": "In 60 minutes", "short_label": "60 minutes"},
]


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: Annotated[str, Field(min_length=1, max_length=60)]
    quantity: Annotated[int, Field(strict=True, ge=1, le=12)]
    options: Annotated[dict[str, StrictInt | Annotated[list[StrictInt], Field(max_length=12)]], Field(max_length=12)]


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: UUID
    branch: Annotated[str, Field(min_length=1, max_length=40)]
    slot: Literal["asap", "30m", "60m"]
    items: Annotated[list[Item], Field(min_length=1, max_length=25)]


@app.exception_handler(psycopg.OperationalError)
async def database_unavailable(_request: Request, _error: psycopg.OperationalError):
    return JSONResponse(status_code=503, content={"detail": "The local database is unavailable. Try again shortly."})


@app.get("/", include_in_schema=False)
def storefront():
    if not SITE.is_file():
        raise HTTPException(503, "Run prepare_storefront.py with the approved kro. HTML first.")
    return FileResponse(SITE)


@app.get("/api/v1/health")
def health():
    with connect() as connection:
        connection.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/api/v1/catalog")
def catalog():
    with connect() as connection:
        products, options = load_menu(connection)
        return {
            "products": list(products.values()), "options": options,
            "branches": branches(connection), "pickup_slots": PICKUP_SLOTS,
        }


def receipt(connection, order_id):
    order = connection.execute("""
        SELECT o.order_id, b.name AS branch, o.pickup_at, o.total_cents
        FROM pickup_orders o JOIN branches b ON b.code = o.branch_code
        WHERE o.order_id = %s
    """, (order_id,)).fetchone()
    if order is None:
        raise HTTPException(404, "Pickup order not found.")
    order["items"] = list(connection.execute("""
        SELECT product_slug AS product_id, product_name AS name, quantity, unit_price_cents,
            ARRAY(SELECT choice_label FROM order_item_options chosen
                  WHERE chosen.order_id = line.order_id AND chosen.line_number = line.line_number
                  ORDER BY group_code, choice_number) AS options
        FROM order_items line WHERE order_id = %s ORDER BY line_number
    """, (order_id,)))
    return order


@app.get("/api/v1/orders/{order_id}")
def order_receipt(order_id: UUID):
    with connect() as connection:
        return receipt(connection, order_id)


@app.post("/api/v1/orders")
def place_order(order: Order):
    payload = order.model_dump_json(exclude={"order_id"})
    canonical = json.dumps(json.loads(payload), sort_keys=True, separators=(",", ":")).encode()
    request_hash = hashlib.sha256(canonical).hexdigest()

    with connect() as connection:
        if not connection.execute("SELECT 1 FROM branches WHERE code = %s", (order.branch,)).fetchone():
            raise HTTPException(422, "Choose an available pickup branch.")
        created = connection.execute("""
            INSERT INTO pickup_orders (order_id, request_hash, branch_code, pickup_at, total_cents)
            VALUES (%s, %s, %s, now() + make_interval(mins => %s), 0)
            ON CONFLICT (order_id) DO NOTHING RETURNING order_id
        """, (order.order_id, request_hash, order.branch, PICKUP_MINUTES[order.slot])).fetchone()
        if created is None:
            saved = connection.execute(
                "SELECT request_hash FROM pickup_orders WHERE order_id = %s", (order.order_id,)
            ).fetchone()
            if saved["request_hash"] != request_hash:
                raise HTTPException(409, "That order reference already belongs to a different order.")
            return receipt(connection, order.order_id)

        products, options = load_menu(connection)
        try:
            lines, quantities = price_items(order.items, products, options)
        except CheckoutError as error:
            raise HTTPException(422, str(error)) from error

        available = {
            row["product_slug"]: row["quantity"]
            for row in connection.execute("""
                SELECT product_slug, quantity FROM branch_stock
                WHERE branch_code = %s AND product_slug = ANY(%s)
                ORDER BY product_slug FOR UPDATE
            """, (order.branch, list(quantities)))
        }
        for slug, quantity in quantities.items():
            if available.get(slug, 0) < quantity:
                raise HTTPException(409, f"{products[slug]['name']} has {available.get(slug, 0)} left at this branch.")

        total = 0
        for index, line in enumerate(lines):
            connection.execute(
                "INSERT INTO order_items VALUES (%s,%s,%s,%s,%s,%s)",
                (order.order_id, index, line["product_id"], line["name"], line["quantity"], line["unit_price_cents"]),
            )
            for choice in line["choices"]:
                connection.execute("INSERT INTO order_item_options VALUES (%s,%s,%s,%s,%s,%s)", (order.order_id, index, *choice))
            total += line["quantity"] * line["unit_price_cents"]

        for slug, quantity in quantities.items():
            connection.execute("""
                UPDATE branch_stock SET quantity = quantity - %s
                WHERE branch_code = %s AND product_slug = %s
            """, (quantity, order.branch, slug))
        connection.execute("UPDATE pickup_orders SET total_cents = %s WHERE order_id = %s", (total, order.order_id))
        return receipt(connection, order.order_id)

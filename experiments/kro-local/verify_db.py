"""Smoke-test a running local experiment. Test orders change its inventory."""

import argparse
from collections import Counter
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from db import connect
from pickup_fixture import generate

BASE_URL = "http://127.0.0.1:8000/api/v1"
BRANCH = "sta-mesa"
PRODUCT = "croissant"


def api(path, payload=None):
    body = None if payload is None else json.dumps(payload).encode()
    request = Request(BASE_URL + path, data=body, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=12) as response:
        return json.load(response)


def stock():
    with connect() as connection:
        return connection.execute("""
            SELECT quantity FROM branch_stock WHERE branch_code = %s AND product_slug = %s
        """, (BRANCH, PRODUCT)).fetchone()["quantity"]


def verify_fixture(seed, count):
    fixture = generate(seed, count)
    submitted = fixture["orders"]
    order_ids = [row["request"]["order_id"] for row in submitted]

    def stock_snapshot(connection):
        return {
            (row["branch_code"], row["product_slug"]): row["quantity"]
            for row in connection.execute("SELECT branch_code, product_slug, quantity FROM branch_stock")
        }

    with connect() as connection:
        before = stock_snapshot(connection)
        existing = {
            str(row["order_id"])
            for row in connection.execute(
                "SELECT order_id FROM pickup_orders WHERE order_id = ANY(%s::uuid[])",
                (order_ids,),
            )
        }
    used = Counter()
    for row in submitted:
        payload = row["request"]
        order_id = payload["order_id"]
        receipt = api("/orders", payload)
        assert receipt["order_id"] == order_id
        assert receipt["total_cents"] == row["expected_total_cents"]
        assert receipt["items"][0]["options"] == row["expected_choices"]
        assert receipt == api("/orders/" + order_id) == api("/orders", payload)
        if order_id not in existing:
            for item in payload["items"]:
                used[payload["branch"], item["product_id"]] += item["quantity"]
    with connect() as connection:
        after = stock_snapshot(connection)
    assert after == {key: quantity - used[key] for key, quantity in before.items()}
    print(f"Synthetic pickup passed: {len(submitted)} receipts, exact retries and stock checks.")


def main():
    assert api("/health") == {"status": "ok"}
    menu = api("/catalog")
    assert len(menu["products"]) == 29
    product = next(item for item in menu["products"] if item["id"] == PRODUCT)
    before = stock()
    assert 1 <= before < 300, "Run with the seeded stock of 30 for this check."

    def order(items):
        return {"order_id": str(uuid4()), "branch": BRANCH, "slot": "30m", "items": items}

    item = {"product_id": PRODUCT, "quantity": 1, "options": {"serving": 1}}
    payload = order([item])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(lambda value: api("/orders", value), [payload, payload])
    assert first == second == api("/orders/" + payload["order_id"])
    assert first["total_cents"] == product["price_cents"]
    assert first["items"][0]["options"] == ["Warmed"]
    assert stock() == before - 1

    oversized = order([dict(item, quantity=12)] * (before // 12) + (
        [dict(item, quantity=before % 12)] if before % 12 else []
    ))
    try:
        api("/orders", oversized)
    except HTTPError as error:
        assert error.code == 409, error
    else:
        raise AssertionError("Expected insufficient stock")
    try:
        api("/orders/" + oversized["order_id"])
    except HTTPError as error:
        assert error.code == 404, error
    else:
        raise AssertionError("Rejected order was saved")

    assert stock() == before - 1
    print("PostgreSQL checkout passed: receipt, duplicate submission, stock decrement, and rollback.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", action="store_true", help="Submit the tiny fixed-seed fixture.")
    parser.add_argument("--seed", type=int, default=20261128)
    parser.add_argument("--orders", type=int, choices=range(1, 11), default=8)
    args = parser.parse_args()
    if args.fixture:
        verify_fixture(args.seed, args.orders)
    else:
        main()

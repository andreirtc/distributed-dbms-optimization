"""Print a small, deterministic synthetic pickup fixture for the local prototype."""

import argparse
from collections import Counter
import json
from pathlib import Path
from random import Random
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

from checkout import price_items


CATALOG = Path(__file__).with_name("catalog.json")
BRANCH_WEIGHTS = {"sta-mesa": 6, "valenzuela": 3, "quezon-city": 2}
SLOT_WEIGHTS = {"asap": 5, "30m": 4, "60m": 2}
FRESH_STOCK = 30


def load_fixture_menu():
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    items = catalog["products"]
    products = {
        item["id"]: {**item, "price_cents": item["price"] * 100}
        for item in items
    }
    if len(products) != len(items):
        raise ValueError("Catalog product IDs must be unique.")
    options = {
        code: {
            **group,
            "multi": group.get("multi", False),
            "values": [(label, pesos * 100) for label, pesos in group["values"]],
        }
        for code, group in catalog["options"].items()
    }
    return products, options


def select_options(item, options, random):
    selection = {}
    for code in sorted(item["groups"], key=lambda code: code != "temperature"):
        if code == "ice" and selection.get("temperature") == 1:
            continue
        group = options[code]
        count = len(group["values"])
        if group["multi"]:
            selection[code] = random.sample(range(count), random.randrange(min(2, count) + 1))
        else:
            selection[code] = random.randrange(count)
    return selection


def generate(seed, count):
    if not 1 <= count <= 10:
        raise ValueError("Use 1 to 10 orders for the tiny fixture.")
    random = Random(seed)
    menu, options = load_fixture_menu()
    rows = []
    demand = Counter()
    product_ids = tuple(menu)
    for index in range(1, count + 1):
        product_id = random.choice(product_ids)
        branch = random.choices(tuple(BRANCH_WEIGHTS), tuple(BRANCH_WEIGHTS.values()))[0]
        slot = random.choices(tuple(SLOT_WEIGHTS), tuple(SLOT_WEIGHTS.values()))[0]
        item = {
            "product_id": product_id,
            "quantity": random.choice((1, 1, 1, 2)),
            "options": select_options(menu[product_id], options, random),
        }
        lines, quantities = price_items([SimpleNamespace(**item)], menu, options)
        line = lines[0]
        demand[branch, product_id] += quantities[product_id]
        if demand[branch, product_id] > FRESH_STOCK:
            raise ValueError(f"Synthetic demand exceeds fresh stock for {branch}/{product_id}.")
        rows.append({
            "request": {
                "order_id": str(uuid5(NAMESPACE_URL, f"kro-local-pickup-fixture:{seed}:{index}")),
                "branch": branch,
                "slot": slot,
                "items": [item],
            },
            "expected_total_cents": line["unit_price_cents"] * item["quantity"],
            "expected_choices": [choice[2] for choice in sorted(line["choices"])],
        })
    return {"synthetic": True, "seed": seed, "orders": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261128)
    parser.add_argument("--orders", type=int, choices=range(1, 11), default=8)
    args = parser.parse_args()
    print(json.dumps(generate(args.seed, args.orders), ensure_ascii=False, indent=2))

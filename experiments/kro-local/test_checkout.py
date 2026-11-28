import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from checkout import CheckoutError, price_items


class CheckoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        catalog = json.loads(Path(__file__).with_name("catalog.json").read_text())
        cls.products = {
            p["id"]: {**p, "price_cents": p["price"] * 100} for p in catalog["products"]
        }
        cls.options = {
            code: {
                **group, "multi": group.get("multi", False),
                "values": [(label, price * 100) for label, price in group["values"]],
            }
            for code, group in catalog["options"].items()
        }

    def line(self, slug, quantity=1, **changes):
        selections = {
            code: [] if self.options[code]["multi"] else 0
            for code in self.products[slug]["groups"]
        }
        if changes.get("temperature") == 1:
            selections.pop("ice", None)
        return SimpleNamespace(product_id=slug, quantity=quantity, options=selections | changes)

    def price(self, *items):
        return price_items(items, self.products, self.options)

    def test_defaults_price_for_every_item(self):
        for slug, product in self.products.items():
            with self.subTest(product=slug):
                lines, demand = self.price(self.line(slug))
                self.assertEqual(lines[0]["unit_price_cents"], product["price_cents"])
                self.assertEqual(demand[slug], 1)

    def test_hot_upsize_oat_milk_and_extra_shot(self):
        lines, demand = self.price(
            self.line("spanish", temperature=1, size=1, milk=1, shots=1),
            self.line("spanish", quantity=2),
        )
        self.assertEqual(lines[0]["unit_price_cents"], self.products["spanish"]["price_cents"] + 8500)
        self.assertNotIn("ice", [choice[0] for choice in lines[0]["choices"]])
        self.assertEqual(demand["spanish"], 3)

    def test_rejects_invalid_choice_shapes(self):
        for changes in ({"milk": True}, {"milk": 999}, {"toppings": [0, 0]}, {"toppings": 0},
                        {"temperature": 1, "ice": 0}, {"serving": 1}):
            with self.subTest(changes=changes), self.assertRaises(CheckoutError):
                self.price(self.line("spanish", **changes))


if __name__ == "__main__":
    unittest.main()

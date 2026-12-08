"""Unit tests for the Option B 29/120 catalog seeder (no PostgreSQL required)."""

from __future__ import annotations

import unittest

import seed_catalog


class TestSeedCatalog(unittest.TestCase):
    def test_load_29_flagship_products(self) -> None:
        branches, products = seed_catalog.load_catalog_rows(mode="29")
        self.assertEqual(len(branches), 3)
        self.assertEqual(len(products), 29)
        self.assertEqual([p["position"] for p in products], list(range(29)))
        self.assertTrue(all(not p["presentation"].get("draft") for p in products))

    def test_load_120_full_products_and_option_b_shape(self) -> None:
        branches, products = seed_catalog.load_catalog_rows(mode="120")
        self.assertEqual(len(branches), 3)
        self.assertEqual(len(products), 120)
        self.assertEqual(len({p["product_slug"] for p in products}), 120)
        self.assertEqual(len({p["position"] for p in products}), 120)

        by_slug = {p["product_slug"]: p for p in products}
        latte = by_slug["cafe-latte"]
        self.assertEqual(latte["category"], "coffee")
        self.assertEqual(latte["price_cents"], 12500)
        self.assertEqual(latte["options_json"]["size"]["values"][1], ["Upsize 16 oz", 2500])
        self.assertTrue(latte["presentation"]["draft"])

        tiramisu = by_slug["tiramisu"]
        self.assertEqual(tiramisu["category"], "bakehouse")
        self.assertEqual(tiramisu["options_json"], {})

        for p in products:
            self.assertIn(p["category"], seed_catalog.VALID_CATEGORIES)
            self.assertGreater(p["price_cents"], 0)
            self.assertIsInstance(p["options_json"], dict)
            self.assertIsInstance(p["presentation"], dict)
            for grp in p["options_json"].values():
                self.assertIn("label", grp)
                self.assertIn("multi", grp)
                for label, surcharge in grp["values"]:
                    self.assertTrue(label)
                    self.assertIsInstance(surcharge, int)
                    self.assertGreaterEqual(surcharge, 0)

    def test_preserves_sample_seed_positions_without_collision(self) -> None:
        sample_slugs = {"spanish", "seasalt", "matcha", "chocolate", "ube-frappe", "croissant", "tiramisu"}
        sample_positions = set(range(7))
        _, new_products = seed_catalog.load_catalog_rows(
            mode="120",
            existing_slugs=sample_slugs,
            occupied_positions=sample_positions,
        )
        self.assertEqual(len(new_products), 113)
        new_positions = {p["position"] for p in new_products}
        self.assertEqual(len(new_positions), 113)
        self.assertTrue(new_positions.isdisjoint(sample_positions))
        self.assertTrue({p["product_slug"] for p in new_products}.isdisjoint(sample_slugs))

    def test_normalize_dsn_handles_pg_env_and_sqlalchemy_prefix(self) -> None:
        self.assertEqual(seed_catalog.normalize_dsn(None), "")
        self.assertEqual(seed_catalog.normalize_dsn(""), "")
        self.assertEqual(
            seed_catalog.normalize_dsn("postgresql+psycopg://u:p@127.0.0.1:5432/coffee_db"),
            "postgresql://u:p@127.0.0.1:5432/coffee_db",
        )
        self.assertEqual(
            seed_catalog.normalize_dsn("postgres+psycopg://u:p@localhost/coffee_db"),
            "postgresql://u:p@localhost/coffee_db",
        )

    def test_validate_server_target_guards_remote_and_replicas(self) -> None:
        seed_catalog.validate_server_target(None, "off", False, 0, allow_remote=False)
        seed_catalog.validate_server_target("127.0.0.1/32", "off", False, 0, allow_remote=False)
        seed_catalog.validate_server_target("::1/128", "off", False, 0, allow_remote=False)
        with self.assertRaises(RuntimeError):
            seed_catalog.validate_server_target("192.168.1.20/32", "off", False, 0, allow_remote=False)
        seed_catalog.validate_server_target("192.168.1.20/32", "off", False, 0, allow_remote=True)

        # Always refuse read-only, physical standby, or logical subscriber
        with self.assertRaises(RuntimeError):
            seed_catalog.validate_server_target("127.0.0.1/32", "on", False, 0, allow_remote=True)
        with self.assertRaises(RuntimeError):
            seed_catalog.validate_server_target("127.0.0.1/32", "off", True, 0, allow_remote=True)
        with self.assertRaises(RuntimeError):
            seed_catalog.validate_server_target("127.0.0.1/32", "off", False, 2, allow_remote=True)

    def test_existing_drift_warning(self) -> None:
        existing = {"spanish": ("Old Spanish Name", "coffee", 11000)}
        fixture = [{"product_slug": "spanish", "name": "Spanish Condensed Latte", "category": "coffee", "price_cents": 11500}]
        warnings = seed_catalog.find_existing_drift(existing, fixture)
        self.assertEqual(len(warnings), 1)
        self.assertIn("spanish", warnings[0])
        self.assertIn("price_cents", warnings[0])


if __name__ == "__main__":
    unittest.main()

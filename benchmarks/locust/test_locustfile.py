"""Offline unit tests verifying `benchmarks/locust/locustfile.py` matches `backend/` contracts 1-to-1."""

from __future__ import annotations

import json
from pathlib import Path
import random
import sys
import unittest
import uuid


LOCUST_DIR = Path(__file__).resolve().parent
REPO_ROOT = LOCUST_DIR.parents[1]
sys.path.insert(0, str(LOCUST_DIR))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "data"))

import locustfile as lf  # noqa: E402
import seed_catalog  # noqa: E402


class TestLocustLoadSuite(unittest.TestCase):
    def test_guest_token_matches_backend_digest_format(self) -> None:
        tokens = {lf.generate_guest_token() for _ in range(25)}
        self.assertEqual(len(tokens), 25)
        for tok in tokens:
            self.assertRegex(tok, lf.GUEST_TOKEN_RE)

    def test_storefront_headers_include_same_origin_and_optional_guest_token(self) -> None:
        base = lf.storefront_headers("http://127.0.0.1:8000/")
        self.assertEqual(base["Origin"], "http://127.0.0.1:8000")
        self.assertEqual(base["Sec-Fetch-Site"], "same-origin")
        self.assertNotIn("X-Guest-Receipt-Token", base)

        tok = lf.generate_guest_token()
        guest = lf.storefront_headers("http://192.168.1.10:8000", guest_token=tok)
        self.assertEqual(guest["Origin"], "http://192.168.1.10:8000")
        self.assertEqual(guest["X-Guest-Receipt-Token"], tok)

    def test_option_selections_satisfy_backend_price_lines_for_all_120_products(self) -> None:
        _, rows = seed_catalog.load_catalog_rows(mode="120")
        self.assertEqual(len(rows), 120)
        rng = random.Random(20261218)

        for prod in rows:
            groups = prod["options_json"]
            for _ in range(5):
                sel = lf.build_option_selections(groups, rng)
                expected_keys = set(groups.keys())
                if "temperature" in groups:
                    temp_idx = sel["temperature"]
                    self.assertIsInstance(temp_idx, int)
                    temp_label = groups["temperature"]["values"][temp_idx][0]
                    if str(temp_label).casefold() == "hot":
                        expected_keys.discard("ice")
                        self.assertNotIn("ice", sel)
                self.assertEqual(set(sel.keys()), expected_keys)

                for code, choice in sel.items():
                    grp = groups[code]
                    vals = grp["values"]
                    if grp["multi"]:
                        self.assertIsInstance(choice, list)
                        self.assertEqual(len(choice), len(set(choice)))
                        for idx in choice:
                            self.assertIsInstance(idx, int)
                            self.assertTrue(0 <= idx < len(vals))
                    else:
                        self.assertIsInstance(choice, int)
                        self.assertTrue(0 <= choice < len(vals))

    def test_checkout_payload_matches_backend_pydantic_schema(self) -> None:
        branches, rows = seed_catalog.load_catalog_rows(mode="120")
        branch_codes = [b["branch_code"] for b in branches]
        api_products = [
            {
                "id": p["product_slug"],
                "name": p["name"],
                "category": p["category"],
                "price_cents": p["price_cents"],
                "options": p["options_json"],
            }
            for p in rows
        ]
        rng = random.Random(42)
        for _ in range(50):
            payload = lf.build_checkout_payload(api_products, branch_codes, rng)
            self.assertEqual(set(payload.keys()), {"order_id", "branch", "slot", "items"})
            uuid.UUID(payload["order_id"])
            self.assertIn(payload["branch"], branch_codes)
            self.assertIn(payload["slot"], lf.PICKUP_SLOTS)
            self.assertTrue(1 <= len(payload["items"]) <= 3)
            for line in payload["items"]:
                self.assertEqual(set(line.keys()), {"product_id", "quantity", "options"})
                self.assertTrue(1 <= line["quantity"] <= 12)
                self.assertIsInstance(line["options"], dict)
            # Strictly no client-supplied totals or user_id
            self.assertNotIn("total_cents", payload)
            self.assertNotIn("user_id", payload)

    def test_branch_override_pins_branch_code(self) -> None:
        branches, rows = seed_catalog.load_catalog_rows(mode="29")
        branch_codes = [b["branch_code"] for b in branches]
        rng = random.Random(7)
        payload = lf.build_checkout_payload(rows, branch_codes, rng, branch_override="valenzuela")
        self.assertEqual(payload["branch"], "valenzuela")


if __name__ == "__main__":
    unittest.main()

"""Unit tests for the Option B synthetic data generator (no PostgreSQL required)."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import re
import unittest

import generate_synthetic_orders as gen


class TestSyntheticOrderGenerator(unittest.TestCase):
    def setUp(self) -> None:
        self.as_of = datetime.fromisoformat(gen.DEFAULT_AS_OF)
        self.products = [
            gen.ProductSpec(p["product_slug"], p["name"], p["price_cents"], p["options_json"])
            for p in gen.SAMPLE_PRODUCTS
        ]
        self.product_map = {p.slug: p for p in self.products}

    def test_determinism_independent_of_product_input_order(self) -> None:
        users_a = list(gen.iter_synthetic_users(20, 20261208, self.as_of, 180))
        users_b = list(gen.iter_synthetic_users(20, 20261208, self.as_of, 180))
        self.assertEqual(users_a, users_b)

        uids = [u[0] for u in users_a]
        # Reverse product and branch order to prove sorting by slug/code keeps output byte-identical.
        batches_a = list(
            gen.iter_order_batches(
                100, uids, list(gen.SAMPLE_BRANCHES), self.products, 20261208, self.as_of, 180, 0.25, 40, gen.ANA_DEMO_USER_ID
            )
        )
        batches_b = list(
            gen.iter_order_batches(
                100,
                uids,
                list(reversed(gen.SAMPLE_BRANCHES)),
                list(reversed(self.products)),
                20261208,
                self.as_of,
                180,
                0.25,
                40,
                gen.ANA_DEMO_USER_ID,
            )
        )
        self.assertEqual(batches_a, batches_b)

    def test_pinned_ana_user_does_not_shift_other_orders_rng(self) -> None:
        uids = [u[0] for u in gen.iter_synthetic_users(30, 20261208, self.as_of, 180)]
        with_ana = [
            row
            for ob, _ in gen.iter_order_batches(
                250, uids, list(gen.SAMPLE_BRANCHES), self.products, 20261208, self.as_of, 180, 0.25, 250, gen.ANA_DEMO_USER_ID
            )
            for row in ob
        ]
        without_ana = [
            row
            for ob, _ in gen.iter_order_batches(
                250, uids, list(gen.SAMPLE_BRANCHES), self.products, 20261208, self.as_of, 180, 0.25, 250, None
            )
            for row in ob
        ]
        # Every order except the pinned idx % 200 == 0 slot must be 100% identical!
        for idx, (row_a, row_b) in enumerate(zip(with_ana, without_ana), start=1):
            if idx % 200 == 0 and row_a[2] is not None:
                self.assertEqual(row_a[2], gen.ANA_DEMO_USER_ID)
                self.assertEqual(row_a[6], row_b[6])  # same total_cents
            else:
                self.assertEqual(row_a, row_b)

    def test_all_option_b_constraints_and_integrity_rules(self) -> None:
        users = list(gen.iter_synthetic_users(30, 20261208, self.as_of, 180))
        pw_regex = re.compile(r"^\$(argon2|2[aby]\$)")
        user_id_set = {gen.ANA_DEMO_USER_ID}
        emails: set[str] = set()
        for uid, email, pw_hash, full_name, is_synth, created_at in users:
            self.assertNotIn(email, emails)
            emails.add(email)
            user_id_set.add(uid)
            self.assertRegex(pw_hash, pw_regex)
            self.assertGreaterEqual(len(pw_hash), 20)
            self.assertTrue(full_name.strip())
            self.assertTrue(is_synth)
            self.assertLessEqual(created_at, self.as_of)

        uids = [u[0] for u in users]
        orders: list[tuple] = []
        items: list[tuple] = []
        for o_batch, i_batch in gen.iter_order_batches(
            250, uids, list(gen.SAMPLE_BRANCHES), self.products, 20261208, self.as_of, 180, 0.25, 64, gen.ANA_DEMO_USER_ID
        ):
            orders.extend(o_batch)
            items.extend(i_batch)

        self.assertEqual(len(orders), 250)
        items_by_order: dict = {}
        for row in items:
            order_id, line_no, slug, name, qty, unit_price, opts_json = row
            items_by_order.setdefault(order_id, []).append(row)
            self.assertGreaterEqual(line_no, 1)
            self.assertIn(slug, self.product_map)
            self.assertTrue(name)
            self.assertTrue(1 <= qty <= 12)
            self.assertGreater(unit_price, 0)
            opts = json.loads(opts_json)
            self.assertIsInstance(opts, dict)
            allowed_keys = set(self.product_map[slug].options_json.keys())
            self.assertTrue(set(opts.keys()) <= allowed_keys)
            if opts.get("temperature") == "Hot":
                self.assertNotIn("ice", opts)

        window_start = self.as_of - timedelta(days=180)
        guest_count = 0
        ana_count = 0
        for order_id, req_hash, uid, guest_hash, branch, pickup_at, total_cents, is_synth, created_at in orders:
            self.assertEqual(len(req_hash), 64)
            self.assertIn(branch, gen.SAMPLE_BRANCHES)
            self.assertTrue(is_synth)
            self.assertGreaterEqual(created_at, window_start)
            self.assertLessEqual(created_at, self.as_of)
            self.assertGreaterEqual(pickup_at, created_at)
            if uid is None:
                guest_count += 1
                self.assertIsNotNone(guest_hash)
                self.assertEqual(len(guest_hash), 64)
            else:
                self.assertIn(uid, user_id_set)
                self.assertIsNone(guest_hash)
                if uid == gen.ANA_DEMO_USER_ID:
                    ana_count += 1

            order_lines = items_by_order[order_id]
            self.assertEqual([r[1] for r in order_lines], list(range(1, len(order_lines) + 1)))
            expected_total = sum(r[4] * r[5] for r in order_lines)
            self.assertEqual(total_cents, expected_total)

        self.assertGreater(guest_count, 0)
        self.assertGreater(ana_count, 0)

    def test_normalize_dsn_handles_pg_env_and_sqlalchemy_prefix(self) -> None:
        self.assertEqual(gen.normalize_dsn(None), "")
        self.assertEqual(gen.normalize_dsn("   "), "")
        self.assertEqual(
            gen.normalize_dsn("postgresql+psycopg://u:p@127.0.0.1:5432/coffee_db"),
            "postgresql://u:p@127.0.0.1:5432/coffee_db",
        )
        self.assertEqual(
            gen.normalize_dsn("postgres+psycopg://u:p@localhost/coffee_db"),
            "postgresql://u:p@localhost/coffee_db",
        )
        self.assertEqual(gen.normalize_dsn("host=127.0.0.1 dbname=coffee_db"), "host=127.0.0.1 dbname=coffee_db")

    def test_validate_server_target_guards_remote_and_replicas(self) -> None:
        # Allowed: Unix socket (None) and IPv4/IPv6 loopback on Primary
        gen.validate_server_target(None, "off", False, 0, allow_remote=False)
        gen.validate_server_target("127.0.0.1/32", "off", False, 0, allow_remote=False)
        gen.validate_server_target("::1/128", "off", False, 0, allow_remote=False)

        # Blocked without --allow-remote: remote LAN IP
        with self.assertRaises(RuntimeError):
            gen.validate_server_target("192.168.1.50/32", "off", False, 0, allow_remote=False)
        # Allowed with --allow-remote when Primary
        gen.validate_server_target("192.168.1.50/32", "off", False, 0, allow_remote=True)

        # ALWAYS blocked (even with --allow-remote): read-only, standby recovery, or logical subscriber!
        with self.assertRaises(RuntimeError):
            gen.validate_server_target("127.0.0.1/32", "on", False, 0, allow_remote=True)
        with self.assertRaises(RuntimeError):
            gen.validate_server_target("127.0.0.1/32", "off", True, 0, allow_remote=True)
        with self.assertRaises(RuntimeError):
            gen.validate_server_target("127.0.0.1/32", "off", False, 1, allow_remote=True)


if __name__ == "__main__":
    unittest.main()

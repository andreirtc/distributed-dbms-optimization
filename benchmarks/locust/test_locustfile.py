"""Offline contract and regression tests for `benchmarks/locust/locustfile.py`."""

from __future__ import annotations

from http.cookiejar import Cookie, CookieJar
from pathlib import Path
import random
import sys
import unittest
import uuid

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "locust"))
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
        guest = lf.storefront_headers("https://192.168.1.10:8443/", guest_token=tok)
        self.assertEqual(guest["Origin"], "https://192.168.1.10:8443")
        self.assertEqual(guest["X-Guest-Receipt-Token"], tok)

        overridden = lf.storefront_headers(
            "https://192.168.1.10:8443",
            origin_override="https://kro.local/",
        )
        self.assertEqual(overridden["Origin"], "https://kro.local")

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

    def test_rate_limited_shared_login_records_failure_and_fails_auth_benchmark_gate(self) -> None:
        # Regression test for Windows 1 review: 429 shared login must NOT silently pass with 0 /me/orders.
        ok, err = lf.evaluate_login_response(429, None)
        self.assertFalse(ok)
        self.assertIn("429", err or "")

        ok_missing_cookie, err_missing = lf.evaluate_login_response(200, None)
        self.assertFalse(ok_missing_cookie)
        self.assertIn("kro_session", err_missing or "")

        ok_valid, err_valid = lf.evaluate_login_response(200, "valid-session-token")
        self.assertTrue(ok_valid)
        self.assertIsNone(err_valid)

        coord = lf.SharedAuthCoordinator()
        login_calls = 0

        def simulated_429_login() -> tuple[str | None, str | None]:
            nonlocal login_calls
            login_calls += 1
            _, reason = lf.evaluate_login_response(429, None)
            return None, reason

        cookie1, reason1 = coord.acquire(simulated_429_login)
        cookie2, reason2 = coord.acquire(simulated_429_login)
        self.assertIsNone(cookie1)
        self.assertIsNone(cookie2)
        self.assertEqual(login_calls, 1)
        self.assertIn("429", reason1 or "")
        self.assertEqual(reason1, reason2)

        auth_env = {"KRO_DEMO_EMAIL": "ana@example.com", "KRO_DEMO_PASSWORD": "secret"}
        self.assertTrue(lf.auth_required_from_env(auth_env))
        gate_error = lf.check_authenticated_benchmark_gate(
            auth_required=lf.auth_required_from_env(auth_env),
            history_success_count=0,
            auth_failure_reason=coord.failure_reason,
        )
        self.assertIsNotNone(gate_error)
        self.assertIn("0 successful history requests", gate_error or "")
        self.assertIn("429", gate_error or "")

        # When history samples were recorded, authenticated gate passes cleanly.
        self.assertIsNone(
            lf.check_authenticated_benchmark_gate(
                auth_required=True,
                history_success_count=12,
                auth_failure_reason=None,
            )
        )

        # Intentional guest-only run (neither credential set) passes with 0 history samples.
        self.assertFalse(lf.auth_required_from_env({}))
        self.assertIsNone(
            lf.check_authenticated_benchmark_gate(
                auth_required=lf.auth_required_from_env({}),
                history_success_count=0,
                auth_failure_reason=None,
            )
        )

    def test_checkout_409_separates_stock_shortages_and_fails_unexpected_conflicts(self) -> None:
        # 200 completed order stays under the primary saved-order metric
        name_ok, ok, err = lf.classify_checkout_response(
            200, '{"order_id":"abc"}', allow_stock_409=True, role="guest"
        )
        self.assertEqual(name_ok, "POST /api/v1/orders (guest)")
        self.assertTrue(ok)
        self.assertIsNone(err)

        # Expected stock shortage gets its own metric bucket when allow_stock_409=True
        name_oos, ok_oos, err_oos = lf.classify_checkout_response(
            409,
            '{"detail":"Insufficient stock for croissant."}',
            allow_stock_409=True,
            role="account",
        )
        self.assertEqual(name_oos, "POST /api/v1/orders (account - stock 409)")
        self.assertTrue(ok_oos)
        self.assertIsNone(err_oos)

        # Expected stock shortage fails when KRO_ALLOW_409=0
        name_oos_strict, ok_strict, err_strict = lf.classify_checkout_response(
            409,
            '{"detail":"Insufficient stock for croissant."}',
            allow_stock_409=False,
            role="guest",
        )
        self.assertEqual(name_oos_strict, "POST /api/v1/orders (guest)")
        self.assertFalse(ok_strict)
        self.assertIn("Insufficient stock", err_strict or "")

        # Unexpected 409 (e.g. idempotency conflict) ALWAYS fails even when allow_stock_409=True
        name_conflict, ok_conflict, err_conflict = lf.classify_checkout_response(
            409,
            '{"detail":"That order reference already belongs to a different order."}',
            allow_stock_409=True,
            role="guest",
        )
        self.assertEqual(name_conflict, "POST /api/v1/orders (guest)")
        self.assertFalse(ok_conflict)
        self.assertIn("already belongs", err_conflict or "")

    def test_shared_login_preserves_cookie_scope_across_guest_checkout_and_history(self) -> None:
        """Regression test for Windows 1 re-review: login -> guest checkout/receipt -> /me/orders."""

        class StrictScopeCookieJar(CookieJar):
            """Mirrors RequestsCookieJar.get() raising on duplicate same-name cookies across domains."""

            def get(self, name: str, default: str | None = None) -> str | None:
                matches = [c.value for c in self if c.name == name]
                if len(matches) > 1:
                    raise RuntimeError(f"CookieConflictError: multiple cookies for {name}")
                return matches[0] if matches else default

        def make_host_cookie(value: str, domain: str = "127.0.0.1", path: str = "/") -> Cookie:
            return Cookie(
                version=0,
                name="kro_session",
                value=value,
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=False,
                domain_initial_dot=False,
                path=path,
                path_specified=True,
                secure=False,
                expires=None,
                discard=True,
                comment=None,
                comment_url=None,
                rest={"HttpOnly": None},
                rfc2109=False,
            )

        coord = lf.SharedAuthCoordinator()
        login_client_jar = StrictScopeCookieJar()
        follower_client_jar = StrictScopeCookieJar()

        # 1. Login client receives a host-scoped kro_session cookie from FastAPI /api/v1/auth/login
        def simulated_login() -> tuple[Cookie, None]:
            scoped = make_host_cookie("tok-scoped-123", domain="127.0.0.1", path="/")
            login_client_jar.set_cookie(scoped)
            entries = lf.get_cookie_entries(login_client_jar, "kro_session")
            return entries[-1], None

        shared1, err1 = coord.acquire(simulated_login)
        self.assertIsNone(err1)
        assert shared1 is not None
        lf.ensure_session_cookie(login_client_jar, shared1, "kro_session")

        # Must NOT add a second domainless cookie on the login client
        login_entries = lf.get_cookie_entries(login_client_jar, "kro_session")
        self.assertEqual(len(login_entries), 1)
        self.assertEqual(login_entries[0].domain, "127.0.0.1")
        self.assertEqual(login_entries[0].path, "/")
        self.assertEqual(login_client_jar.get("kro_session"), "tok-scoped-123")

        # 2. Follower virtual user receives the shared cookie with identical host/path scope
        shared2, err2 = coord.acquire(simulated_login)
        self.assertIsNone(err2)
        assert shared2 is not None
        lf.ensure_session_cookie(follower_client_jar, shared2, "kro_session")
        follower_entries = lf.get_cookie_entries(follower_client_jar, "kro_session")
        self.assertEqual(len(follower_entries), 1)
        self.assertEqual(follower_entries[0].domain, "127.0.0.1")
        self.assertEqual(follower_client_jar.get("kro_session"), "tok-scoped-123")

        # 3. Same login client runs guest checkout + receipt: session cookie is removed during guest calls
        saved = lf.remove_cookie_entries(login_client_jar, "kro_session")
        self.assertEqual(len(saved), 1)
        self.assertIsNone(login_client_jar.get("kro_session"))
        # ... simulated POST /api/v1/orders (guest) + GET /api/v1/orders/{id} (guest) happen here ...
        lf.restore_cookie_entries(login_client_jar, saved)

        # 4. Same login client runs GET /api/v1/me/orders: exact single host-scoped cookie restored
        restored_entries = lf.get_cookie_entries(login_client_jar, "kro_session")
        self.assertEqual(len(restored_entries), 1)
        self.assertEqual(restored_entries[0].domain, "127.0.0.1")
        self.assertEqual(restored_entries[0].path, "/")
        self.assertEqual(login_client_jar.get("kro_session"), "tok-scoped-123")

    def test_derive_user_seed_is_reproducible_across_workers(self) -> None:
        self.assertEqual(lf.derive_user_seed(2026, 1, 0), 2026 + 1)
        self.assertEqual(lf.derive_user_seed(2026, 1, 0), lf.derive_user_seed(2026, 1, 0))
        self.assertNotEqual(lf.derive_user_seed(2026, 1, 0), lf.derive_user_seed(2026, 2, 0))
        self.assertNotEqual(lf.derive_user_seed(2026, 1, 0), lf.derive_user_seed(2026, 1, 1))

    def test_history_success_count_from_stats_aggregates_for_multiprocess(self) -> None:
        class FakeEntry:
            def __init__(self, num_requests: int, num_failures: int) -> None:
                self.num_requests = num_requests
                self.num_failures = num_failures

        class FakeStats:
            def __init__(self, mapping: dict[tuple[str, str], FakeEntry]) -> None:
                self._mapping = mapping

            def get(self, name: str, method: str) -> FakeEntry | None:
                return self._mapping.get((name, method))

        empty_stats = FakeStats({})
        self.assertEqual(lf.history_success_count_from_stats(empty_stats), 0)

        all_failed = FakeStats({("GET /api/v1/me/orders (page 1)", "GET"): FakeEntry(5, 5)})
        self.assertEqual(lf.history_success_count_from_stats(all_failed), 0)

        master_aggregated = FakeStats({(lf.HISTORY_PAGE1_METRIC, "GET"): FakeEntry(42, 2)})
        self.assertEqual(lf.history_success_count_from_stats(master_aggregated), 40)

    def test_guest_run_with_history_tag_fails_instead_of_exiting_zero(self) -> None:
        class FakeOptions:
            def __init__(self, tags: object = None, exclude_tags: object = None) -> None:
                self.tags = tags
                self.exclude_tags = exclude_tags

        self.assertTrue(lf.history_tag_selected_from_options(FakeOptions(["history"])))
        self.assertTrue(lf.history_tag_selected_from_options(FakeOptions("read, history")))
        self.assertFalse(lf.history_tag_selected_from_options(FakeOptions("my_history")))
        self.assertFalse(lf.history_tag_selected_from_options(FakeOptions([])))
        self.assertFalse(lf.history_tag_selected_from_options(FakeOptions(None)))
        self.assertTrue(lf.history_tag_excluded_from_options(FakeOptions(exclude_tags=["history"])))
        self.assertFalse(lf.history_tag_excluded_from_options(FakeOptions(exclude_tags="not_history")))

        # Guest run + --tags history must FAIL rather than exiting 0 with zero samples
        err = lf.check_authenticated_benchmark_gate(
            auth_required=False,
            history_success_count=0,
            history_tag_selected=True,
        )
        self.assertIsNotNone(err)
        self.assertIn("--tags history", err or "")

        # --exclude-tags history skips the history gate even when credentials are set
        self.assertIsNone(
            lf.check_authenticated_benchmark_gate(
                auth_required=True,
                history_success_count=0,
                history_tag_excluded=True,
            )
        )

        # Regular untagged guest run still passes cleanly with 0 history samples
        self.assertIsNone(
            lf.check_authenticated_benchmark_gate(
                auth_required=False,
                history_success_count=0,
                history_tag_selected=False,
            )
        )


if __name__ == "__main__":
    unittest.main()

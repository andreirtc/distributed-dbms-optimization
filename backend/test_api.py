from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
from secrets import token_urlsafe
from threading import Barrier
from time import monotonic
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, select, text, update
from sqlalchemy.engine import make_url

from backend.auth import SESSION_COOKIE
from backend.main import create_app
from schema.models import BranchStock, PickupOrder, User, UserSession


ORIGIN = "https://testserver"
ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "test-only passphrase 42!"
stock = BranchStock.__table__
orders = PickupOrder.__table__
users = User.__table__
sessions = UserSession.__table__


class ProcessTests(unittest.TestCase):
    def test_split_configuration_and_legacy_override(self):
        with patch.dict(os.environ, {
            "DATABASE_URL": "postgresql://legacy@localhost/coffee",
            "WRITE_DATABASE_URL": "postgresql://write@localhost/coffee",
            "READ_DATABASE_URL": "postgresql://read@localhost/coffee",
        }):
            with TestClient(create_app()) as client:
                self.assertEqual(client.app.state.engine.url.username, "write")
                self.assertEqual(client.app.state.read_engine.url.username, "read")
            with TestClient(create_app(database_url="")) as client:
                self.assertIsNone(client.app.state.engine)
                self.assertIsNone(client.app.state.read_engine)
            with TestClient(create_app(database_url="postgresql://explicit@localhost/coffee")) as client:
                self.assertEqual(client.app.state.engine.url.username, "explicit")
                self.assertIs(client.app.state.read_engine, client.app.state.engine)

    def test_health_does_not_require_database(self):
        with TestClient(create_app(database_url="", storefront_path=ROOT / "nonexistent-build.html")) as client:
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json(), {"status": "ok"})
            self.assertEqual(client.post("/health").status_code, 405)
            self.assertEqual(client.get("/api/v1/health").status_code, 503)
            self.assertEqual(client.get("/").status_code, 503)


class PostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = os.environ.get("GATE2_TEST_DATABASE_URL") or dotenv_values(
            ROOT / ".env.gate2-test"
        ).get("GATE2_TEST_DATABASE_URL")
        if not url:
            raise unittest.SkipTest("Set GATE2_TEST_DATABASE_URL for the isolated PostgreSQL suite.")
        target = make_url(url)
        if target.database != "coffee_gate2_test" or target.host not in {"localhost", "127.0.0.1", "::1"}:
            raise RuntimeError("Integration tests require the isolated local coffee_gate2_test database.")
        cls.url = url
        cls.app = create_app(database_url=url, storefront_origin=ORIGIN)
        cls.client = TestClient(cls.app, base_url=ORIGIN)
        cls.client.__enter__()
        cls.addClassCleanup(cls.client.__exit__, None, None, None)
        cls.engine = cls.app.state.engine

    def setUp(self):
        self.client.cookies.clear()

    def account(self, client=None):
        client = client or self.client
        email = f"test-{uuid4().hex}@example.test"
        account = {"email": email, "password": PASSWORD, "full_name": "Test Customer"}
        registered = client.post("/api/v1/auth/register", json=account)
        self.assertEqual(registered.status_code, 201, registered.text)
        signed_in = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
        self.assertEqual(signed_in.status_code, 200, signed_in.text)
        return account, registered, signed_in

    def stock_quantity(self, slug):
        with self.engine.connect() as conn:
            return conn.scalar(select(stock.c.quantity).where(
                stock.c.branch_code == "sta-mesa", stock.c.product_slug == slug
            ))

    def set_stock(self, slug, quantity):
        with self.engine.begin() as conn:
            conn.execute(update(stock).where(
                stock.c.branch_code == "sta-mesa", stock.c.product_slug == slug
            ).values(quantity=quantity))

    def prepare_stock(self, slug, quantity):
        self.addCleanup(self.set_stock, slug, self.stock_quantity(slug))
        self.set_stock(slug, quantity)

    def pickup(self, **changes):
        return {
            "order_id": str(uuid4()), "branch": "sta-mesa", "slot": "asap",
            "items": [{"product_id": "croissant", "quantity": 1, "options": {"serving": 1}}],
            **changes,
        }

    def guest_order(self, payload, token):
        return self.client.post("/api/v1/orders", json=payload, headers={"X-Guest-Receipt-Token": token})

    def test_readiness_and_seeded_catalog(self):
        self.assertEqual(self.client.get("/api/v1/health").json(), {"status": "ok"})
        catalog = self.client.get("/api/v1/catalog").json()
        self.assertEqual(len(catalog["products"]), 120)
        self.assertEqual(len(catalog["branches"]), 3)
        croissant = next(p for p in catalog["products"] if p["id"] == "croissant")
        self.assertEqual(croissant["options"]["serving"]["values"][1], ["Warmed", 0])
        self.assertEqual(croissant["price_cents"], 9500)
        self.assertEqual({slot["code"] for slot in catalog["pickup_slots"]}, {"asap", "30m", "60m"})

    def test_catalog_uses_read_pool_and_accounts_use_primary(self):
        app = create_app(database_url=self.url, read_database_url=self.url, storefront_origin=ORIGIN)
        read_statements = []

        @event.listens_for(app.state.read_engine, "before_cursor_execute")
        def capture_read(_conn, _cursor, statement, _parameters, _context, _many):
            read_statements.append(statement.lower())

        with TestClient(app, base_url=ORIGIN) as client:
            self.assertEqual(len(client.get("/api/v1/catalog").json()["products"]), 120)
            self.assertTrue(any("products" in statement for statement in read_statements))
            with app.state.read_engine.connect() as conn:
                self.assertEqual(conn.scalar(text("SHOW transaction_read_only")), "on")
            read_statements.clear()
            self.prepare_stock("croissant", 2)
            self.account(client)
            saved = client.post("/api/v1/orders", json=self.pickup())
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(client.get("/api/v1/me/orders").json()["orders"], [saved.json()])
            self.assertEqual(client.get("/api/v1/orders/" + saved.json()["order_id"]).status_code, 200)
            self.assertEqual(client.post("/api/v1/auth/logout").status_code, 204)
            self.assertEqual(read_statements, [])

    def test_read_pool_outage_is_visible_without_blocking_primary_history(self):
        app = create_app(
            database_url=self.url,
            read_database_url="postgresql://unused@127.0.0.1:1/coffee_gate2_test",
            storefront_origin=ORIGIN,
        )
        with TestClient(app, base_url=ORIGIN) as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(client.get("/api/v1/health").status_code, 503)
            self.assertEqual(client.get("/api/v1/catalog").status_code, 503)
            self.account(client)
            self.assertEqual(client.get("/api/v1/me/orders").status_code, 200)

    def test_read_only_database_is_unready_and_rejects_writes(self):
        app = create_app(database_url=self.url, storefront_origin=ORIGIN)

        @event.listens_for(app.state.engine, "connect")
        def set_read_only(conn, _record):
            conn.execute("SET default_transaction_read_only = on")
            conn.commit()

        with TestClient(app, base_url=ORIGIN) as client:
            self.assertEqual(client.get("/health").status_code, 200)
            ready = client.get("/api/v1/health")
            register = client.post("/api/v1/auth/register", json={
                "email": "read-only@example.test", "password": PASSWORD, "full_name": "Test Customer",
            })
            checkout = client.post("/api/v1/orders", json=self.pickup(), headers={
                "X-Guest-Receipt-Token": token_urlsafe(32),
            })
            for result in (ready, register, checkout):
                self.assertEqual(result.status_code, 503, result.text)
                self.assertEqual(result.json()["detail"], "The configured database is read-only.")

    def test_register_login_logout_and_secret_handling(self):
        account, registered, login = self.account()
        self.assertNotIn("password_hash", registered.json())
        for flag in ("httponly", "samesite=lax", "secure"):
            self.assertIn(flag, login.headers["set-cookie"].lower())
        self.assertEqual(login.headers["cache-control"], "no-store")
        token = self.client.cookies[SESSION_COOKIE]
        digest = sha256(token.encode()).hexdigest()
        with self.engine.connect() as conn:
            stored_password = conn.scalar(select(users.c.password_hash).where(users.c.email == account["email"]))
            stored_token = conn.scalar(select(sessions.c.token_hash).where(sessions.c.token_hash == digest))
        self.assertTrue(stored_password.startswith("$argon2id$"))
        self.assertEqual(stored_token, digest)
        self.assertNotEqual(stored_token, token)
        self.assertEqual(self.client.post("/api/v1/auth/register", json=account).status_code, 409)
        self.assertEqual(self.client.post(
            "/api/v1/auth/login", json={"email": account["email"], "password": "wrong"},
        ).status_code, 401)
        self.assertEqual(self.client.post("/api/v1/auth/logout").status_code, 204)
        self.client.cookies.set(SESSION_COOKIE, token)
        self.assertEqual(self.client.get("/api/v1/me/orders").status_code, 401)
        self.assertEqual(self.client.post("/api/v1/orders", json=self.pickup()).status_code, 401)

    def test_rejects_cross_site_post_and_redacts_validation_input(self):
        credentials = {"email": "csrf@example.test", "password": PASSWORD, "full_name": "Test Customer"}
        blocked = self.client.post("/api/v1/auth/register", json=credentials, headers={"Origin": "https://other.test"})
        self.assertEqual(blocked.status_code, 403)
        blocked = self.client.post("/api/v1/auth/logout", headers={"Sec-Fetch-Site": "same-site"})
        self.assertEqual(blocked.status_code, 403)
        invalid = self.client.post("/api/v1/auth/register", json={**credentials, "password": "hidden"})
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn("hidden", invalid.text)

    def test_owned_history_and_cursor(self):
        self.prepare_stock("croissant", 10)
        self.account()
        first = self.client.post("/api/v1/orders", json=self.pickup())
        second = self.client.post("/api/v1/orders", json=self.pickup())
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        page = self.client.get("/api/v1/me/orders", params={"limit": 1}).json()
        self.assertEqual(page["orders"], [second.json()])
        next_page = self.client.get(
            "/api/v1/me/orders", params={"limit": 1, "cursor": page["next_cursor"]}
        ).json()
        self.assertEqual(next_page, {"orders": [first.json()], "next_cursor": None})
        self.assertEqual(self.client.get("/api/v1/me/orders", params={"cursor": "invalid"}).status_code, 422)
        other = TestClient(self.app, base_url=ORIGIN)
        self.addCleanup(other.close)
        self.account(other)
        self.assertEqual(other.get("/api/v1/me/orders").json()["orders"], [])
        self.assertEqual(other.get("/api/v1/orders/" + first.json()["order_id"]).status_code, 404)

    def test_guest_receipt_retry_and_timestamp(self):
        self.prepare_stock("croissant", 2)
        token = token_urlsafe(32)
        payload = self.pickup()
        receipt_path = "/api/v1/orders/" + payload["order_id"]
        self.assertEqual(self.client.post("/api/v1/orders", json=payload).status_code, 422)
        self.assertEqual(self.guest_order({**payload, "total_cents": 1}, token).status_code, 422)
        first = self.guest_order(payload, token)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["total_cents"], 9500)
        self.assertEqual(first.json()["items"][0]["selected_options"], {"serving": "Warmed"})
        self.assertEqual(self.guest_order(payload, token).json(), first.json())
        self.assertEqual(self.stock_quantity("croissant"), 1)
        self.assertEqual(self.guest_order({**payload, "slot": "30m"}, token).status_code, 409)
        self.assertEqual(self.guest_order(payload, token_urlsafe(32)).status_code, 404)
        self.assertEqual(self.client.get(receipt_path).status_code, 404)
        self.assertEqual(self.client.get(receipt_path, headers={"X-Guest-Receipt-Token": token}).json(), first.json())
        with self.engine.connect() as conn:
            saved = conn.execute(select(orders).where(orders.c.order_id == UUID(payload["order_id"]))).mappings().one()
        self.assertEqual(saved["created_at"], saved["pickup_at"])
        self.assertIsNone(saved["user_id"])
        self.assertEqual(saved["guest_receipt_token_hash"], sha256(token.encode()).hexdigest())
        self.account()
        self.assertEqual(self.client.get("/api/v1/me/orders").json()["orders"], [])

    def test_revoked_session_clears_cookie_before_guest_retry(self):
        self.prepare_stock("croissant", 1)
        self.account()
        session_digest = sha256(self.client.cookies[SESSION_COOKIE].encode()).hexdigest()
        with self.engine.begin() as conn:
            conn.execute(delete(sessions).where(sessions.c.token_hash == session_digest))

        payload, token = self.pickup(), token_urlsafe(32)
        rejected = self.guest_order(payload, token)
        self.assertEqual(rejected.status_code, 401, rejected.text)
        for flag in ("max-age=0", "path=/", "httponly", "secure", "samesite=lax"):
            self.assertIn(flag, rejected.headers["set-cookie"].lower())
        self.assertNotIn(SESSION_COOKIE, self.client.cookies)
        self.assertEqual(self.stock_quantity("croissant"), 1)
        retry = self.guest_order(payload, token)
        self.assertEqual(retry.status_code, 200, retry.text)
        with self.engine.connect() as conn:
            saved_user = conn.scalar(select(orders.c.user_id).where(
                orders.c.order_id == UUID(payload["order_id"])
            ))
        self.assertIsNone(saved_user)
        self.assertEqual(self.stock_quantity("croissant"), 0)

    def test_checkout_times_out_on_locked_stock_and_can_retry(self):
        self.prepare_stock("croissant", 1)
        payload, token = self.pickup(), token_urlsafe(32)
        with self.engine.begin() as blocker:
            self.assertEqual(blocker.scalar(text("SHOW statement_timeout")), "5s")
            blocker.execute(select(stock.c.quantity).where(
                stock.c.branch_code == "sta-mesa", stock.c.product_slug == "croissant",
            ).with_for_update()).one()
            started = monotonic()
            busy = self.guest_order(payload, token)
            self.assertLess(monotonic() - started, 5)
            self.assertEqual(busy.status_code, 503, busy.text)
            self.assertEqual(busy.headers.get("Retry-After"), "1")
            provisional_order = blocker.scalar(select(orders.c.order_id).where(
                orders.c.order_id == UUID(payload["order_id"])
            ))
            self.assertIsNone(provisional_order)

        self.assertEqual(self.stock_quantity("croissant"), 1)
        retry = self.guest_order(payload, token)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(self.stock_quantity("croissant"), 0)

    def test_shortage_rolls_back_partial_order(self):
        self.prepare_stock("croissant", 1)
        self.prepare_stock("tiramisu", 0)
        payload = self.pickup(items=[
            {"product_id": "croissant", "quantity": 1, "options": {"serving": 0}},
            {"product_id": "tiramisu", "quantity": 1, "options": {}},
        ])
        token = token_urlsafe(32)
        self.assertEqual(self.guest_order(payload, token).status_code, 409)
        self.assertEqual(self.stock_quantity("croissant"), 1)
        self.assertEqual(self.stock_quantity("tiramisu"), 0)
        with self.engine.connect() as conn:
            self.assertIsNone(conn.scalar(select(orders.c.order_id).where(
                orders.c.order_id == UUID(payload["order_id"])
            )))

    def run_two_orders(self, orders_to_send):
        barrier = Barrier(2, timeout=5)

        def checkout(pair):
            barrier.wait()
            return self.guest_order(*pair)

        with ThreadPoolExecutor(max_workers=2) as executor:
            return list(executor.map(checkout, orders_to_send, timeout=20))

    def test_two_buyers_compete_for_last_item(self):
        self.prepare_stock("croissant", 1)
        responses = self.run_two_orders([(self.pickup(), token_urlsafe(32)) for _ in range(2)])
        self.assertEqual(sorted(result.status_code for result in responses), [200, 409])
        self.assertEqual(self.stock_quantity("croissant"), 0)

    def test_concurrent_duplicate_debits_once(self):
        self.prepare_stock("croissant", 1)
        order = (self.pickup(), token_urlsafe(32))
        first, second = self.run_two_orders([order, order])
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(first.json(), second.json())
        self.assertEqual(self.stock_quantity("croissant"), 0)

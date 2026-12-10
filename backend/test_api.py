from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
from secrets import token_urlsafe
from threading import Barrier
import unittest
from uuid import UUID, uuid4

from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import select, update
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

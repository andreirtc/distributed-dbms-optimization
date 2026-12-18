"""Reproducible Locust HTTP load-testing suite for the merged Gate 2/3/4 FastAPI backend.

Targets Menard's merged Option B routes (`backend/main.py`, `backend/auth.py`, `backend/orders.py`):
  - `GET  /api/v1/health`                 (Primary readiness check)
  - `GET  /api/v1/catalog`                (120-product catalog; routes to HAProxy :5434 in Gate 4)
  - `GET  /api/v1/me/orders?limit=20`     (Authenticated keyset-paginated order history; directly
                                           exercises Gate 3's partial composite index!)
  - `POST /api/v1/orders`                 (Transactional checkout with `FOR UPDATE` row locks;
                                           both Guest `X-Guest-Receipt-Token` and Account flows)
  - `GET  /api/v1/orders/{order_id}`      (Authorized receipt lookup)

Key design choices (no fabricated delays, zero hardcoded secrets):
  - Pure payload builders are importable without `locust` installed for fast CI/unit tests.
  - Supports `KRO_SHARE_AUTH_COOKIE=1` (default) so a single authenticated login cookie is
    shared across virtual users without tripping Menard's 20/min per-IP `AuthLimiter`.
  - Respects `Origin` and `Sec-Fetch-Site: same-origin` headers required by `require_storefront_origin`.
  - Treats `409 Conflict` on checkout as an expected stock-exhaustion response when `KRO_ALLOW_409=1`
    (default), so real `5xx` errors remain clearly visible while inventory locks stay honest.
"""

from __future__ import annotations

import os
import random
import re
import secrets
import threading
from typing import Any
import uuid


GUEST_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
PICKUP_SLOTS = ("asap", "30m", "60m")
SLOT_WEIGHTS = (0.45, 0.35, 0.20)
DEFAULT_BRANCHES = ("sta-mesa", "valenzuela", "quezon-city")
BRANCH_WEIGHTS = {"sta-mesa": 0.55, "valenzuela": 0.27, "quezon-city": 0.18}


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return float(raw.strip())


def generate_guest_token() -> str:
    """Return a 32-byte base64url token (43 chars) matching `backend/auth.py:token_digest`."""
    return secrets.token_urlsafe(32)


def storefront_headers(host: str, guest_token: str | None = None) -> dict[str, str]:
    """Build same-origin headers satisfying `backend/auth.py:require_storefront_origin`."""
    headers = {
        "Origin": host.rstrip("/"),
        "Sec-Fetch-Site": "same-origin",
    }
    if guest_token:
        headers["X-Guest-Receipt-Token"] = guest_token
    return headers


def build_option_selections(options_json: dict[str, Any], rng: random.Random) -> dict[str, int | list[int]]:
    """Build valid Option B index selections matching `backend/orders.py:price_lines` 1-to-1.

    Rules enforced by the backend:
      - Every group in `options_json` must be present EXCEPT `ice` MUST be omitted when
        `temperature` selects `"Hot"` (case-insensitive).
      - `multi == False` -> single integer index `0..len(values)-1`.
      - `multi == True`  -> list of unique integer indices (may be empty `[]`).
    """
    selected: dict[str, int | list[int]] = {}
    is_hot = False

    if "temperature" in options_json:
        temp_vals = options_json["temperature"].get("values") or []
        if temp_vals:
            temp_idx = rng.randrange(len(temp_vals))
            selected["temperature"] = temp_idx
            is_hot = str(temp_vals[temp_idx][0]).casefold() == "hot"

    for group_code in sorted(options_json.keys()):
        if group_code == "temperature":
            continue
        if is_hot and group_code == "ice":
            continue
        group = options_json[group_code]
        values = group.get("values") or []
        if not values:
            selected[group_code] = [] if group.get("multi") else 0
            continue
        if group.get("multi"):
            pick_count = rng.choices((0, 1, 2), weights=(0.65, 0.25, 0.10), k=1)[0]
            pick_count = min(pick_count, len(values))
            selected[group_code] = sorted(rng.sample(range(len(values)), k=pick_count))
        else:
            selected[group_code] = rng.randrange(len(values))

    return selected


def build_checkout_payload(
    products: list[dict[str, Any]],
    branches: list[str],
    rng: random.Random,
    branch_override: str | None = None,
    order_id: str | None = None,
    max_lines: int = 3,
) -> dict[str, Any]:
    """Build an exact `Checkout` request body (`extra='forbid'`, zero client prices/user_id)."""
    if not products:
        raise ValueError("Cannot build checkout payload with an empty product catalog.")
    branch_pool = list(branches) if branches else list(DEFAULT_BRANCHES)
    if branch_override and branch_override in branch_pool:
        branch_code = branch_override
    else:
        weights = [BRANCH_WEIGHTS.get(b, 1.0 / len(branch_pool)) for b in branch_pool]
        branch_code = rng.choices(branch_pool, weights=weights, k=1)[0]

    slot = rng.choices(PICKUP_SLOTS, weights=SLOT_WEIGHTS, k=1)[0]
    line_count = rng.randint(1, max(1, min(max_lines, len(products))))
    chosen_products = rng.sample(products, k=line_count)

    lines: list[dict[str, Any]] = []
    for prod in chosen_products:
        slug = prod.get("id") or prod.get("product_slug")
        if not slug:
            raise ValueError(f"Product entry missing 'id'/'product_slug': {prod!r}")
        opts = prod.get("options") if "options" in prod else prod.get("options_json", {})
        lines.append(
            {
                "product_id": str(slug),
                "quantity": rng.choices((1, 2), weights=(0.85, 0.15), k=1)[0],
                "options": build_option_selections(opts or {}, rng),
            }
        )

    return {
        "order_id": order_id or str(uuid.uuid4()),
        "branch": branch_code,
        "slot": slot,
        "items": lines,
    }


# ---------------------------------------------------------------------------
# Locust runtime classes (guarded so pure helpers import cleanly without locust)
# ---------------------------------------------------------------------------
try:
    from locust import HttpUser, between, task

    _SHARED_AUTH_LOCK = threading.Lock()
    _SHARED_SESSION_COOKIE: str | None = None
    _SHARED_AUTH_FAILED = False

    class CoffeeShopUser(HttpUser):
        """Mixed coffee-shop shopper exercising catalog reads, paginated history, and checkout."""

        wait_time = between(
            env_float("KRO_WAIT_MIN", 0.2),
            env_float("KRO_WAIT_MAX", 0.8),
        )

        def on_start(self) -> None:
            seed_env = os.environ.get("KRO_RNG_SEED")
            self.rng = random.Random(int(seed_env) + id(self)) if seed_env else random.Random()
            self.enable_writes = env_bool("KRO_ENABLE_WRITES", True)
            self.allow_409 = env_bool("KRO_ALLOW_409", True)
            self.branch_override = (os.environ.get("KRO_BRANCH") or "").strip() or None
            self.catalog_products: list[dict[str, Any]] = []
            self.catalog_branches: list[str] = list(DEFAULT_BRANCHES)
            self.authenticated = False

            self._fetch_catalog()
            self._maybe_authenticate()

        def _fetch_catalog(self) -> None:
            with self.client.get("/api/v1/catalog", name="GET /api/v1/catalog", catch_response=True) as resp:
                if resp.status_code != 200:
                    resp.failure(f"Expected 200 from catalog, got {resp.status_code}")
                    return
                data = resp.json()
                prods = data.get("products") or []
                branches = [b["code"] for b in (data.get("branches") or []) if "code" in b]
                if not prods:
                    resp.failure("Catalog returned 0 products")
                    return
                self.catalog_products = prods
                if branches:
                    self.catalog_branches = branches
                resp.success()

        def _maybe_authenticate(self) -> None:
            global _SHARED_SESSION_COOKIE, _SHARED_AUTH_FAILED
            email = (os.environ.get("KRO_DEMO_EMAIL") or "").strip()
            password = os.environ.get("KRO_DEMO_PASSWORD") or ""
            if not email or not password:
                return

            share_cookie = env_bool("KRO_SHARE_AUTH_COOKIE", True)
            if share_cookie:
                with _SHARED_AUTH_LOCK:
                    if _SHARED_SESSION_COOKIE:
                        self.client.cookies.set("kro_session", _SHARED_SESSION_COOKIE)
                        self.authenticated = True
                        return
                    if _SHARED_AUTH_FAILED:
                        return
                    cookie = self._login_once(email, password)
                    if cookie:
                        _SHARED_SESSION_COOKIE = cookie
                        self.authenticated = True
                    else:
                        _SHARED_AUTH_FAILED = True
            else:
                if self._login_once(email, password):
                    self.authenticated = True

        def _login_once(self, email: str, password: str) -> str | None:
            headers = storefront_headers(self.host)
            with self.client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": password},
                headers=headers,
                name="POST /api/v1/auth/login",
                catch_response=True,
            ) as resp:
                if resp.status_code == 200:
                    resp.success()
                    return resp.cookies.get("kro_session") or self.client.cookies.get("kro_session")
                if resp.status_code == 429:
                    # Single-worker 20/min login limiter reached; skip auth gracefully instead of crashing.
                    resp.success()
                    return None
                resp.failure(f"Login failed with HTTP {resp.status_code}")
                return None

        @task(6)
        def browse_catalog(self) -> None:
            self._fetch_catalog()

        @task(1)
        def check_health(self) -> None:
            self.client.get("/api/v1/health", name="GET /api/v1/health")

        @task(5)
        def view_my_orders(self) -> None:
            if not self.authenticated:
                return
            with self.client.get(
                "/api/v1/me/orders?limit=20",
                name="GET /api/v1/me/orders (page 1)",
                catch_response=True,
            ) as resp:
                if resp.status_code != 200:
                    resp.failure(f"Expected 200 on /me/orders, got {resp.status_code}")
                    return
                body = resp.json()
                cursor = body.get("next_cursor")
                resp.success()

            if cursor:
                self.client.get(
                    f"/api/v1/me/orders?limit=20&cursor={cursor}",
                    name="GET /api/v1/me/orders (page 2)",
                )

        @task(2)
        def guest_checkout_and_receipt(self) -> None:
            if not self.enable_writes or not self.catalog_products:
                return
            token = generate_guest_token()
            payload = build_checkout_payload(
                self.catalog_products,
                self.catalog_branches,
                self.rng,
                branch_override=self.branch_override,
                max_lines=2,
            )
            headers = storefront_headers(self.host, guest_token=token)
            # Send checkout without session cookie so guest path is genuinely exercised
            saved_cookie = self.client.cookies.get("kro_session")
            if saved_cookie:
                self.client.cookies.pop("kro_session", None)
            try:
                with self.client.post(
                    "/api/v1/orders",
                    json=payload,
                    headers=headers,
                    name="POST /api/v1/orders (guest)",
                    catch_response=True,
                ) as resp:
                    if resp.status_code == 200:
                        order_id = resp.json().get("order_id")
                        resp.success()
                    elif resp.status_code == 409 and self.allow_409:
                        resp.success()
                        return
                    else:
                        resp.failure(f"Guest checkout HTTP {resp.status_code}: {resp.text[:120]}")
                        return

                if order_id:
                    self.client.get(
                        f"/api/v1/orders/{order_id}",
                        headers=storefront_headers(self.host, guest_token=token),
                        name="GET /api/v1/orders/{id} (guest)",
                    )
            finally:
                if saved_cookie:
                    self.client.cookies.set("kro_session", saved_cookie)

        @task(1)
        def account_checkout(self) -> None:
            if not self.enable_writes or not self.authenticated or not self.catalog_products:
                return
            payload = build_checkout_payload(
                self.catalog_products,
                self.catalog_branches,
                self.rng,
                branch_override=self.branch_override,
                max_lines=2,
            )
            with self.client.post(
                "/api/v1/orders",
                json=payload,
                headers=storefront_headers(self.host),
                name="POST /api/v1/orders (account)",
                catch_response=True,
            ) as resp:
                if resp.status_code == 200:
                    resp.success()
                elif resp.status_code == 409 and self.allow_409:
                    resp.success()
                else:
                    resp.failure(f"Account checkout HTTP {resp.status_code}: {resp.text[:120]}")

except ImportError:  # pragma: no cover - allows offline unit testing without locust installed
    pass

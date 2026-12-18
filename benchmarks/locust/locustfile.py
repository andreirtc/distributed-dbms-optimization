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
  - Pure payload builders, auth-gate logic, and 409 classifiers are importable without `locust`
    installed for fast CI/unit tests.
  - Supports `KRO_SHARE_AUTH_COOKIE=1` (default) so a single authenticated login cookie is
    shared across virtual users without tripping Menard's 20/min per-IP `AuthLimiter`.
  - Records a login failure whenever authentication is rejected (including HTTP 429) or the
    `kro_session` cookie is missing, and fails the Locust exit code if an authenticated run
    completes with zero successful `/api/v1/me/orders` samples. Intentional guest-only runs
    (both `KRO_DEMO_EMAIL` and `KRO_DEMO_PASSWORD` unset) remain supported.
  - Classifies expected `Insufficient stock for ...` `409 Conflict` shortages under a separate
    metric name when `KRO_ALLOW_409=1` (default) so completed-order throughput stays distinct
    while unexpected `409` conflicts still fail.
  - Respects `Origin` and `Sec-Fetch-Site: same-origin` headers required by
    `require_storefront_origin`.
"""

from __future__ import annotations

import copy
from http.cookiejar import Cookie
import json
import os
import random
import re
import secrets
import sys
import threading
from typing import Any, Callable, Mapping
import uuid


GUEST_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
PICKUP_SLOTS = ("asap", "30m", "60m")
SLOT_WEIGHTS = (0.45, 0.35, 0.20)
DEFAULT_BRANCHES = ("sta-mesa", "valenzuela", "quezon-city")
BRANCH_WEIGHTS = {"sta-mesa": 0.55, "valenzuela": 0.27, "quezon-city": 0.18}
INSUFFICIENT_STOCK_PREFIX = "Insufficient stock for "
HISTORY_PAGE1_METRIC = "GET /api/v1/me/orders (page 1)"


def env_bool(name: str, default: bool, env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    raw = source.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_float(name: str, default: float, env: Mapping[str, str] | None = None) -> float:
    source = os.environ if env is None else env
    raw = source.get(name)
    if raw is None or not raw.strip():
        return default
    return float(raw.strip())


def auth_credentials_from_env(env: Mapping[str, str] | None = None) -> tuple[str, str]:
    source = os.environ if env is None else env
    email = (source.get("KRO_DEMO_EMAIL") or "").strip()
    password = source.get("KRO_DEMO_PASSWORD") or ""
    return email, password


def auth_required_from_env(env: Mapping[str, str] | None = None) -> bool:
    """Return True whenever demo credentials are configured (partial creds also require auth)."""
    email, password = auth_credentials_from_env(env)
    return bool(email or password)


def generate_guest_token() -> str:
    """Return a 32-byte base64url token (43 chars) matching `backend/auth.py:token_digest`."""
    return secrets.token_urlsafe(32)


def storefront_headers(
    host: str,
    guest_token: str | None = None,
    origin_override: str | None = None,
) -> dict[str, str]:
    """Build same-origin headers satisfying `backend/auth.py:require_storefront_origin`."""
    origin = (origin_override or host).rstrip("/")
    headers = {
        "Origin": origin,
        "Sec-Fetch-Site": "same-origin",
    }
    if guest_token:
        headers["X-Guest-Receipt-Token"] = guest_token
    return headers


def evaluate_login_response(status_code: int, cookie: str | None) -> tuple[bool, str | None]:
    """Classify `/api/v1/auth/login` result: reject non-200 (including 429) or missing cookie."""
    if status_code == 200:
        if cookie:
            return True, None
        return False, "Login returned HTTP 200 without kro_session cookie"
    if status_code == 429:
        return False, "Login rate-limited with HTTP 429"
    return False, f"Login failed with HTTP {status_code}"


def extract_error_detail(body_text: str) -> str:
    """Extract FastAPI JSON `detail` string when available, falling back to raw snippet."""
    try:
        parsed = json.loads(body_text)
        if isinstance(parsed, dict) and isinstance(parsed.get("detail"), str):
            return parsed["detail"]
    except (ValueError, TypeError):
        pass
    return (body_text or "").strip()[:120]


def classify_checkout_response(
    status_code: int,
    body_text: str,
    *,
    allow_stock_409: bool,
    role: str,
) -> tuple[str, bool, str | None]:
    """Classify `POST /api/v1/orders` response into `(metric_name, is_success, failure_msg)`.

    Completed orders stay under `POST /api/v1/orders (<role>)`. Expected stock shortages
    (`409` with `Insufficient stock for ...`) are separated into their own metric bucket
    when `allow_stock_409=True` so saved-order throughput is never inflated by shortages,
    while unexpected `409` conflicts (e.g. idempotency mismatch) always fail.
    """
    base_name = f"POST /api/v1/orders ({role})"
    if status_code == 200:
        return base_name, True, None

    detail = extract_error_detail(body_text)
    if status_code == 409:
        is_stock_shortage = detail.startswith(INSUFFICIENT_STOCK_PREFIX)
        if allow_stock_409 and is_stock_shortage:
            return f"POST /api/v1/orders ({role} - stock 409)", True, None
        return base_name, False, f"{role.title()} checkout HTTP 409: {detail}"

    return base_name, False, f"{role.title()} checkout HTTP {status_code}: {detail}"


def _normalize_tag_list(raw_tags: Any) -> set[str]:
    if not raw_tags:
        return set()
    if isinstance(raw_tags, str):
        return {part.strip() for part in raw_tags.split(",") if part.strip()}
    return {str(part).strip() for part in raw_tags if str(part).strip()}


def history_tag_selected_from_options(parsed_options: Any) -> bool:
    """Return True when Locust was launched with `--tags history` (exact token match)."""
    return "history" in _normalize_tag_list(getattr(parsed_options, "tags", None))


def history_tag_excluded_from_options(parsed_options: Any) -> bool:
    """Return True when Locust was launched with `--exclude-tags history` (exact token match)."""
    return "history" in _normalize_tag_list(getattr(parsed_options, "exclude_tags", None))


def check_authenticated_benchmark_gate(
    *,
    auth_required: bool,
    history_success_count: int,
    auth_failure_reason: str | None = None,
    history_tag_selected: bool = False,
    history_tag_excluded: bool = False,
) -> str | None:
    """Return a clear error when an authenticated or `--tags history` run recorded zero `/me/orders` samples."""
    if history_tag_excluded:
        return None
    if history_tag_selected and not auth_required:
        return (
            "History benchmark (--tags history) requires KRO_DEMO_EMAIL and KRO_DEMO_PASSWORD, "
            "but neither was set (0 /api/v1/me/orders samples recorded)."
        )
    if not auth_required and not history_tag_selected:
        return None
    if history_success_count > 0:
        return None
    detail = f" ({auth_failure_reason})" if auth_failure_reason else ""
    return (
        "Authenticated benchmark failed: expected GET /api/v1/me/orders traffic "
        f"but recorded 0 successful history requests{detail}."
    )


def get_cookie_entries(jar: Any, name: str = "kro_session") -> list[Cookie]:
    """Return all Cookie objects matching `name` without triggering `CookieConflictError`."""
    return [c for c in list(jar) if getattr(c, "name", None) == name]


def remove_cookie_entries(jar: Any, name: str = "kro_session") -> list[Cookie]:
    """Remove and return all Cookie objects matching `name`, preserving scope metadata."""
    entries = get_cookie_entries(jar, name)
    for cookie in entries:
        jar.clear(domain=cookie.domain, path=cookie.path, name=cookie.name)
    return entries


def restore_cookie_entries(jar: Any, entries: list[Cookie]) -> None:
    """Restore previously removed Cookie objects with their exact domain/path scope."""
    for cookie in entries:
        jar.set_cookie(copy.copy(cookie))


def ensure_session_cookie(jar: Any, session_cookie: Cookie | str, name: str = "kro_session") -> None:
    """Ensure `jar` holds exactly one `name` cookie without duplicating a host-scoped cookie."""
    target_value = session_cookie.value if isinstance(session_cookie, Cookie) else session_cookie
    existing = get_cookie_entries(jar, name)
    if len(existing) == 1 and existing[0].value == target_value:
        return
    remove_cookie_entries(jar, name)
    if isinstance(session_cookie, Cookie):
        jar.set_cookie(copy.copy(session_cookie))
    else:
        jar.set(name, session_cookie)


class SharedAuthCoordinator:
    """Thread-safe shared session cookie coordinator for Locust virtual users."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.cookie: Cookie | str | None = None
        self.failure_reason: str | None = None

    def reset(self) -> None:
        with self._lock:
            self.cookie = None
            self.failure_reason = None

    def acquire(
        self,
        login_fn: Callable[[], tuple[Cookie | str | None, str | None]],
    ) -> tuple[Cookie | str | None, str | None]:
        with self._lock:
            if self.cookie is not None:
                return self.cookie, None
            if self.failure_reason is not None:
                return None, self.failure_reason
            cookie, reason = login_fn()
            if cookie is not None:
                self.cookie = cookie
                return cookie, None
            self.failure_reason = reason or "Shared login failed"
            return None, self.failure_reason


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
            selected[group_code] = sorted(rng.sample(range(len(values)), pick_count))
        else:
            selected[group_code] = rng.randrange(len(values))

    return selected


def build_checkout_payload(
    products: list[dict[str, Any]],
    branches: list[str],
    rng: random.Random,
    *,
    branch_override: str | None = None,
    max_lines: int = 3,
    order_id: str | None = None,
) -> dict[str, Any]:
    """Construct a strict `Checkout` JSON payload matching `backend/orders.py` (`extra='forbid'`)."""
    if not products:
        raise ValueError("products list must not be empty")
    active_branches = branches or list(DEFAULT_BRANCHES)
    if branch_override:
        branch_code = branch_override
    else:
        weights = [BRANCH_WEIGHTS.get(b, 1.0 / len(active_branches)) for b in active_branches]
        branch_code = rng.choices(active_branches, weights=weights, k=1)[0]

    slot = rng.choices(PICKUP_SLOTS, weights=SLOT_WEIGHTS, k=1)[0]
    line_count = rng.randint(1, max(1, min(max_lines, len(products))))
    chosen = rng.sample(products, k=line_count)

    lines = []
    for prod in chosen:
        slug = prod.get("id") or prod.get("product_slug")
        opts = prod.get("options") if "options" in prod else prod.get("options_json", {})
        lines.append(
            {
                "product_id": slug,
                "quantity": rng.choices((1, 2, 3), weights=(0.75, 0.20, 0.05), k=1)[0],
                "options": build_option_selections(opts or {}, rng),
            }
        )

    return {
        "order_id": order_id or str(uuid.uuid4()),
        "branch": branch_code,
        "slot": slot,
        "items": lines,
    }


def derive_user_seed(base_seed: int, user_index: int, worker_index: int = 0) -> int:
    """Return a reproducible per-user RNG seed across single- and multi-worker runs."""
    return base_seed + (worker_index * 1_000_000) + user_index


def history_success_count_from_stats(stats: Any, metric_name: str = HISTORY_PAGE1_METRIC) -> int:
    """Read aggregated successful `/me/orders` page-1 requests from Locust stats (single or multi-process)."""
    entry = stats.get(metric_name, "GET")
    if entry is None:
        return 0
    return max(0, int(entry.num_requests) - int(entry.num_failures))


# ---------------------------------------------------------------------------
# Locust runtime classes (guarded so pure helpers import cleanly without locust)
# ---------------------------------------------------------------------------
try:
    from locust import HttpUser, between, events, tag, task
    from locust.runners import WorkerRunner

    _SHARED_AUTH = SharedAuthCoordinator()
    _RUN_STATE_LOCK = threading.Lock()
    _USER_SEQ = 0
    _LAST_AUTH_FAILURE: str | None = None

    def _record_auth_failure(reason: str) -> None:
        global _LAST_AUTH_FAILURE
        with _RUN_STATE_LOCK:
            if _LAST_AUTH_FAILURE is None:
                _LAST_AUTH_FAILURE = reason

    def _next_user_index() -> int:
        global _USER_SEQ
        with _RUN_STATE_LOCK:
            _USER_SEQ += 1
            return _USER_SEQ

    @events.test_start.add_listener
    def _on_test_start(environment: Any, **kwargs: Any) -> None:
        global _USER_SEQ, _LAST_AUTH_FAILURE
        _SHARED_AUTH.reset()
        with _RUN_STATE_LOCK:
            _USER_SEQ = 0
            _LAST_AUTH_FAILURE = None

    @events.quitting.add_listener
    def _on_quitting(environment: Any, **kwargs: Any) -> None:
        if isinstance(environment.runner, WorkerRunner):
            return
        history_count = history_success_count_from_stats(environment.stats)
        with _RUN_STATE_LOCK:
            auth_err = _LAST_AUTH_FAILURE or _SHARED_AUTH.failure_reason
        parsed_opts = getattr(environment, "parsed_options", None)
        gate_error = check_authenticated_benchmark_gate(
            auth_required=auth_required_from_env(),
            history_success_count=history_count,
            auth_failure_reason=auth_err,
            history_tag_selected=history_tag_selected_from_options(parsed_opts),
            history_tag_excluded=history_tag_excluded_from_options(parsed_opts),
        )
        if gate_error:
            print(f"[ERROR] {gate_error}", file=sys.stderr)
            environment.process_exit_code = 1

    class CoffeeShopUser(HttpUser):
        """Mixed coffee-shop shopper exercising catalog reads, paginated history, and checkout."""

        wait_time = between(
            env_float("KRO_WAIT_MIN", 0.2),
            env_float("KRO_WAIT_MAX", 0.8),
        )

        def on_start(self) -> None:
            seed_env = os.environ.get("KRO_RNG_SEED")
            if seed_env:
                runner = getattr(self.environment, "runner", None)
                worker_idx = int(getattr(runner, "worker_index", 0) or 0)
                self.rng = random.Random(derive_user_seed(int(seed_env), _next_user_index(), worker_idx))
            else:
                self.rng = random.Random()
            self.enable_writes = env_bool("KRO_ENABLE_WRITES", True)
            self.allow_409 = env_bool("KRO_ALLOW_409", True)
            self.branch_override = (os.environ.get("KRO_BRANCH") or "").strip() or None
            self.origin_override = (os.environ.get("KRO_ORIGIN") or "").strip() or None
            self.client.verify = env_bool("KRO_VERIFY_TLS", True)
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
            email, password = auth_credentials_from_env()
            if not email and not password:
                return
            if not email or not password:
                _record_auth_failure("Both KRO_DEMO_EMAIL and KRO_DEMO_PASSWORD must be set together")
                return

            share_cookie = env_bool("KRO_SHARE_AUTH_COOKIE", True)
            if share_cookie:
                cookie, err = _SHARED_AUTH.acquire(lambda: self._login_once(email, password))
                if cookie is not None:
                    ensure_session_cookie(self.client.cookies, cookie, "kro_session")
                    self.authenticated = True
                elif err:
                    _record_auth_failure(err)
            else:
                cookie, err = self._login_once(email, password)
                if cookie is not None:
                    self.authenticated = True
                elif err:
                    _record_auth_failure(err)

        def _login_once(self, email: str, password: str) -> tuple[Cookie | str | None, str | None]:
            headers = storefront_headers(self.host, origin_override=self.origin_override)
            with self.client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": password},
                headers=headers,
                name="POST /api/v1/auth/login",
                catch_response=True,
            ) as resp:
                entries = get_cookie_entries(self.client.cookies, "kro_session") or get_cookie_entries(
                    resp.cookies, "kro_session"
                )
                cookie_obj: Cookie | None = entries[-1] if entries else None
                cookie_val = cookie_obj.value if cookie_obj is not None else None
                ok, err = evaluate_login_response(resp.status_code, cookie_val)
                if ok and cookie_obj is not None:
                    resp.success()
                    return cookie_obj, None
                resp.failure(err or f"Login failed with HTTP {resp.status_code}")
                return None, err

        @task(6)
        def browse_catalog(self) -> None:
            self._fetch_catalog()

        @task(1)
        def check_health(self) -> None:
            self.client.get("/api/v1/health", name="GET /api/v1/health")

        @tag("history")
        @task(5)
        def view_my_orders(self) -> None:
            if not self.authenticated:
                return
            with self.client.get(
                "/api/v1/me/orders?limit=20",
                name=HISTORY_PAGE1_METRIC,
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
            headers = storefront_headers(
                self.host,
                guest_token=token,
                origin_override=self.origin_override,
            )
            # Send checkout without session cookie so guest path is genuinely exercised,
            # preserving original domain/path scope without triggering CookieConflictError.
            saved_cookies = remove_cookie_entries(self.client.cookies, "kro_session")
            try:
                order_id = None
                with self.client.post(
                    "/api/v1/orders",
                    json=payload,
                    headers=headers,
                    name="POST /api/v1/orders (guest)",
                    catch_response=True,
                ) as resp:
                    metric_name, ok, err = classify_checkout_response(
                        resp.status_code,
                        resp.text,
                        allow_stock_409=self.allow_409,
                        role="guest",
                    )
                    if hasattr(resp, "request_meta") and isinstance(resp.request_meta, dict):
                        resp.request_meta["name"] = metric_name
                    if ok:
                        if resp.status_code == 200:
                            order_id = resp.json().get("order_id")
                        resp.success()
                    else:
                        resp.failure(err or f"Guest checkout HTTP {resp.status_code}")
                        return

                if order_id:
                    self.client.get(
                        f"/api/v1/orders/{order_id}",
                        headers=storefront_headers(
                            self.host,
                            guest_token=token,
                            origin_override=self.origin_override,
                        ),
                        name="GET /api/v1/orders/{id} (guest)",
                    )
            finally:
                if saved_cookies:
                    restore_cookie_entries(self.client.cookies, saved_cookies)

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
                headers=storefront_headers(self.host, origin_override=self.origin_override),
                name="POST /api/v1/orders (account)",
                catch_response=True,
            ) as resp:
                metric_name, ok, err = classify_checkout_response(
                    resp.status_code,
                    resp.text,
                    allow_stock_409=self.allow_409,
                    role="account",
                )
                if hasattr(resp, "request_meta") and isinstance(resp.request_meta, dict):
                    resp.request_meta["name"] = metric_name
                if ok:
                    resp.success()
                else:
                    resp.failure(err or f"Account checkout HTTP {resp.status_code}")

except ImportError:  # pragma: no cover - allows offline unit testing without locust installed
    pass

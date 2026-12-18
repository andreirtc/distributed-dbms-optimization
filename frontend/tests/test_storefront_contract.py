"""Build, offline-asset, syntax, and Option B API contract tests for `frontend/`."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

FRONTEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRONTEND_DIR))

import build as frontend_build  # noqa: E402


class TestStorefrontHandoff(unittest.TestCase):
    def test_all_120_art_assets_exist(self) -> None:
        src = FRONTEND_DIR / "src"
        art = json.loads((src / "catalog-art.json").read_text(encoding="utf-8"))
        self.assertEqual(len(art), 120)
        for slug, entry in art.items():
            for key in ("shelf", "hot"):
                if key in entry:
                    path = src / "assets" / entry[key]
                    self.assertTrue(path.is_file(), f"Missing {key} asset for {slug}: {path}")

    def test_build_offline_bundle_has_no_external_urls_or_unresolved_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "index.html"
            built = frontend_build.build_storefront(target=out_path)
            html = built.read_text(encoding="utf-8")

            self.assertNotIn("kro-asset:", html)
            # No external script/stylesheet/image CDN links (offline LAN rule)
            external_refs = re.findall(r'''(?:src|href)=["']https?://[^"']+["']''', html, flags=re.IGNORECASE)
            self.assertEqual(external_refs, [], f"Unexpected external runtime URLs: {external_refs}")

            # Verify Release 1 Account drawer & all locked Option B API routes are embedded
            for required in (
                'id="account"',
                'class="link-button open-account"',
                'class="menu-account open-account"',
                "/api/v1/catalog",
                "/api/v1/auth/register",
                "/api/v1/auth/login",
                "/api/v1/auth/logout",
                "/api/v1/me/orders",
                "/api/v1/orders",
                "X-Guest-Receipt-Token",
            ):
                self.assertIn(required, html)
            self.assertNotIn('class="hero-chooser"', html)
            self.assertNotIn("data-hero-option=", html)

    def test_app_js_syntax_and_option_b_contract_helpers(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed in this environment")

        app_js_path = FRONTEND_DIR / "src" / "app.js"
        syntax = subprocess.run([node, "--check", str(app_js_path)], capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, f"JS syntax error:\n{syntax.stderr}")

        source = app_js_path.read_text(encoding="utf-8")
        m_consts = re.search(
            r"(const categories = \[.*?\];\s*const CATEGORY_BY_SLUG = \{.*?\};\s*const CANONICAL_OPTION_ORDER = \[.*?\];)",
            source,
            flags=re.DOTALL,
        )
        m_helpers = re.search(
            r"// CONTRACT_HELPERS_START\s*(.*?)\s*// CONTRACT_HELPERS_END",
            source,
            flags=re.DOTALL,
        )
        m_menu_photo = re.search(
            r"(function menuPhoto\(item\) \{.*?\n\})",
            source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(m_consts, "Missing contract constants in src/app.js")
        self.assertIsNotNone(m_helpers, "Missing CONTRACT_HELPERS block in src/app.js")
        self.assertIsNotNone(m_menu_photo, "Missing menuPhoto helper in src/app.js")

        test_script = f"""
const assert = require("node:assert/strict");
{m_consts.group(1)}
{m_helpers.group(1)}
const catalogArt = new Map([["cafe-latte", {{ shelf: "art://cafe-latte" }}]]);
const IMAGES = {{ croissant: "img://croissant", spanish: "img://spanish" }};
{m_menu_photo.group(1)}

// 1. Catalog normalization handles Option B text categories, scrambled JSONB keys, nested presentation, and empty options
const normalized = normalizeCatalog({{
  products: [
    {{
      id: "cafe-latte",
      name: "Café Latte",
      category: "coffee",
      price_cents: 12500,
      presentation: {{ description: "Espresso and milk", ingredients: ["Espresso", "Whole milk"], draft: true }},
      options: {{
        ice: {{ label: "Ice level", multi: false, values: [["Regular ice", 0]] }},
        size: {{ label: "Cup size", multi: false, values: [["Regular 12 oz", 0], ["Upsize 16 oz", 2500]] }},
        temperature: {{ label: "Temperature", multi: false, values: [["Iced", 0], ["Hot", 0]] }}
      }}
    }},
    {{
      id: "tiramisu",
      name: "Classic Espresso Tiramisu",
      category: "bakehouse",
      price_cents: 17500,
      description: "Layered espresso cake",
      ingredients: ["Mascarpone"],
      options: {{}}
    }}
  ]
}});
assert.equal(normalized.length, 2);
assert.equal(normalized[0].category, 0);
assert.equal(normalized[0].price, 125);
assert.equal(normalized[0].draft, true);
assert.deepEqual(normalized[0].groups, ["temperature", "size", "ice"]);
assert.deepEqual(normalized[0].options.size.values[1], ["Upsize 16 oz", 25]);
assert.equal(normalized[1].category, 4);
assert.deepEqual(normalized[1].groups, []);

// 2. Guest receipt token: 32 random bytes -> 43-char base64url (no padding, URL-safe)
const tok1 = generateGuestToken();
const tok2 = generateGuestToken();
assert.equal(tok1.length, 43);
assert.match(tok1, /^[A-Za-z0-9_-]{{43}}$/);
assert.notEqual(tok1, tok2);

// 3. Option B receipt selected_options formatting (single + multi-select + omit As served)
assert.equal(
  formatSelectedOptions({{
    toppings: ["Caramel drizzle", "Cookie crumble"],
    size: "Upsize 16 oz",
    temperature: "Hot"
  }}),
  "Hot · Upsize 16 oz · Caramel drizzle · Cookie crumble"
);
assert.equal(formatSelectedOptions({{ serving: "As served" }}), "");
assert.equal(formatSelectedOptions({{ serving: "Warmed" }}), "Warmed");

// 4. Checkout payload sends zero client prices or buyer IDs
const payload = buildCheckoutPayload("bd195a54-3e9f-45d2-a3a9-47f2841ad04f", "sta-mesa", "30m", [
  {{ productId: "croissant", quantity: 1, selections: {{ serving: 1 }}, total: 95 }}
]);
assert.deepEqual(payload, {{
  order_id: "bd195a54-3e9f-45d2-a3a9-47f2841ad04f",
  branch: "sta-mesa",
  slot: "30m",
  items: [{{ product_id: "croissant", quantity: 1, options: {{ serving: 1 }} }}]
}});
assert.equal("total_cents" in payload, false);
assert.equal("user_id" in payload, false);

// 5. Live-inserted database products without bundled art fall back cleanly by category
const liveNormalized = normalizeCatalog({{
  products: [
    {{ id: "ham-sandwich", name: "Ham Sandwich", category: "bakehouse", price_cents: 16500, presentation: {{}}, options: {{}} }},
    {{ id: "defense-espresso", name: "Defense Espresso", category: "coffee", price_cents: 13000, presentation: {{}}, options: {{}} }}
  ]
}});
assert.equal(liveNormalized[0].category, 4);
assert.deepEqual(liveNormalized[0].ingredients, []);
assert.equal(menuPhoto(liveNormalized[0]), "img://croissant");
assert.equal(menuPhoto(liveNormalized[1]), "img://spanish");
assert.equal(menuPhoto({{ id: "cafe-latte", category: 0 }}), "art://cafe-latte");
console.log("Node Option B contract assertions passed.");
"""
        run = subprocess.run([node, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, f"Node contract test failed:\n{run.stdout}\n{run.stderr}")

    def test_checkout_401_clears_stale_session_cookie_and_blocks_unconfirmed_double_order(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed in this environment")

        source = (FRONTEND_DIR / "src" / "app.js").read_text(encoding="utf-8")
        m_consts = re.search(
            r"(const categories = \[.*?\];\s*const CATEGORY_BY_SLUG = \{.*?\};\s*const CANONICAL_OPTION_ORDER = \[.*?\];)",
            source,
            flags=re.DOTALL,
        )
        m_helpers = re.search(
            r"// CONTRACT_HELPERS_START\s*(.*?)\s*// CONTRACT_HELPERS_END",
            source,
            flags=re.DOTALL,
        )
        m_req = re.search(r"(async function requestJSON\(.*?\n\}\n)", source, flags=re.DOTALL)
        m_clear = re.search(r"(async function clearStaleSessionCookie\(.*?\n\}\n)", source, flags=re.DOTALL)
        m_submit = re.search(r"(async function submitOrder\(\) \{.*)", source, flags=re.DOTALL)
        self.assertIsNotNone(m_consts)
        self.assertIsNotNone(m_helpers)
        self.assertIsNotNone(m_req)
        self.assertIsNotNone(m_clear)
        self.assertIsNotNone(m_submit)

        behavior_script = f"""
const assert = require("node:assert/strict");
{m_consts.group(1)}
{m_helpers.group(1)}
{m_req.group(1)}
{m_clear.group(1)}

let currentUser = {{ user_id: "u-ana", email: "ana@example.com", full_name: "Ana" }};
let myOrders = [];
let ordersNextCursor = null;
let pendingOrder;
let placingOrder = false;
let lastReceipt = null;
let pickup = {{ branch: "valenzuela", time: "30m" }};
let cart = [{{ productId: "croissant", quantity: 1, selections: {{ serving: 1 }}, total: 95 }}];
const guestReceiptTokens = new Map();
const statusEl = {{ textContent: "" }};
const placeEl = {{ isConnected: true, focus() {{}} }};
const orderDialog = {{ open: true }};
const $ = sel => sel === "#place-order" ? placeEl : sel === "#checkout-status" ? statusEl : {{}};
const $$ = () => [];
const saveAccountProfileCache = () => {{}};
const updateAccountButtons = () => {{}};
const refreshOrderCount = () => {{}};
const renderReceipt = () => {{}};
const showModal = () => {{}};
const fetchMyOrders = () => {{}};

let fetchQueue = [];
const fetchLog = [];
global.fetch = async (url, init = {{}}) => {{
  fetchLog.push({{ url, method: init.method || "GET", body: init.body ? JSON.parse(init.body) : null, headers: init.headers || {{}} }});
  const next = fetchQueue.shift();
  if (!next) throw new Error("Unexpected fetch: " + url);
  if (next.throwError) throw next.throwError;
  return {{
    ok: next.status >= 200 && next.status < 300,
    status: next.status,
    async text() {{ return next.body ?? ""; }}
  }};
}};

{m_submit.group(1)}

(async () => {{
  // Scenario 1: Revoked session on checkout -> 401 triggers POST /api/v1/auth/logout -> guest retry succeeds (200)
  fetchQueue = [
    {{ status: 401, body: JSON.stringify({{ detail: "Sign in again" }}) }},
    {{ status: 204, body: "" }},
    {{ status: 200, body: JSON.stringify({{ order_id: "guest-1", total_cents: 9500 }}) }},
  ];
  await submitOrder();
  assert.equal(currentUser, null);
  assert.equal(pendingOrder, undefined);
  assert.equal(fetchLog[0].url, "/api/v1/orders");
  assert.equal(fetchLog[1].url, "/api/v1/auth/logout");
  assert.equal(fetchLog[1].method, "POST");
  assert.match(statusEl.textContent, /guest/i);

  // Second click now checks out cleanly as guest with X-Guest-Receipt-Token
  await submitOrder();
  assert.equal(fetchLog[2].url, "/api/v1/orders");
  assert.ok(fetchLog[2].headers["X-Guest-Receipt-Token"]);
  assert.equal(cart.length, 0);

  // Scenario 2: Timeout (lost response) + revoked session -> 401 preserves pendingOrder.id & blocks guest double-order
  fetchLog.length = 0;
  currentUser = {{ user_id: "u-ana", email: "ana@example.com", full_name: "Ana" }};
  cart = [{{ productId: "croissant", quantity: 1, selections: {{ serving: 1 }}, total: 95 }}];
  const timeoutErr = new Error("Timed out");
  timeoutErr.name = "TimeoutError";
  fetchQueue = [
    {{ throwError: timeoutErr }},
    {{ status: 401, body: JSON.stringify({{ detail: "Sign in again" }}) }},
    {{ status: 204, body: "" }},
  ];
  await submitOrder();
  const originalOrderId = pendingOrder.id;
  assert.equal(pendingOrder.unconfirmed, true);
  assert.equal(pendingOrder.account, true);

  // Retry hits 401 -> clears stale cookie via logout, KEEPS unconfirmed pendingOrder
  await submitOrder();
  assert.equal(currentUser, null);
  assert.equal(pendingOrder.id, originalOrderId);
  assert.equal(fetchLog[2].url, "/api/v1/auth/logout");

  // Attempting guest checkout while unconfirmed account order exists is BLOCKED (no fetch call!)
  const countBeforeGuestAttempt = fetchLog.length;
  await submitOrder();
  assert.equal(fetchLog.length, countBeforeGuestAttempt);
  assert.match(statusEl.textContent, /Sign in again/i);

  // Re-signing in as Ana and retrying replays the EXACT same originalOrderId
  currentUser = {{ user_id: "u-ana", email: "ana@example.com", full_name: "Ana" }};
  fetchQueue = [{{ status: 200, body: JSON.stringify({{ order_id: originalOrderId, total_cents: 9500 }}) }}];
  await submitOrder();
  assert.equal(fetchLog[fetchLog.length - 1].body.order_id, originalOrderId);
  assert.equal(pendingOrder, undefined);
  console.log("Behavioral 401 + unconfirmed-order replay assertions passed.");
}})().catch(err => {{ console.error(err); process.exit(1); }});
"""
        run = subprocess.run([node, "-e", behavior_script], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, f"Behavioral 401 test failed:\n{run.stdout}\n{run.stderr}")


if __name__ == "__main__":
    unittest.main()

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
        self.assertIsNotNone(m_consts, "Missing contract constants in src/app.js")
        self.assertIsNotNone(m_helpers, "Missing CONTRACT_HELPERS block in src/app.js")

        test_script = f"""
const assert = require("node:assert/strict");
{m_consts.group(1)}
{m_helpers.group(1)}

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
console.log("Node Option B contract assertions passed.");
"""
        run = subprocess.run([node, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, f"Node contract test failed:\n{run.stdout}\n{run.stderr}")

    def test_checkout_401_clears_stale_session_cookie_for_guest_retry(self) -> None:
        source = (FRONTEND_DIR / "src" / "app.js").read_text(encoding="utf-8")
        self.assertIn('async function clearStaleSessionCookie()', source)
        self.assertIn('await requestJSON("/api/v1/auth/logout", {method: "POST"})', source)
        self.assertIn(
            'if (error.status === 401) {\n      await clearStaleSessionCookie();',
            source,
        )
        self.assertNotIn("if (error.status === 401 && isAccountCheckout)", source)


if __name__ == "__main__":
    unittest.main()

# Storefront Handoff (`frontend/`) — Option B / Gate 2

**Owner:** Ralph (Chromebook) — **Hosted & Integrated by:** Menard (Windows 1, FastAPI)

## What Is Included
- Ralph's approved `kro.` storefront (`src/template.html`, `src/checkout.css`, `src/visual-stage.css`, `src/app.js`) with all **120 product shelf/studio assets** (`src/catalog-art.json` + `src/assets/`, ~7.4 MB total, zero external CDN dependencies — 100% offline LAN ready).
- Aligned 1-to-1 with our merged **Option B API contract** (`site-docs/api-contract.md`, PR #12):
  - Reads `GET /api/v1/catalog` with text `category` slugs (`coffee`, `matcha-series`, `non-coffee`, `frappes`, `bakehouse`) and per-product `options` (`products.options_json`), keeping option display order consistent even after PostgreSQL `JSONB` key sorting.
  - Submits `POST /api/v1/orders` with `{order_id, branch, slot, items: [{product_id, quantity, options}]}` using zero-based choice indices (no client-supplied prices or `user_id`).
  - Renders saved receipts (`item.selected_options` JSONB object snapshot, saved `unit_price_cents`, Manila pickup time, and copyable order UUID).
  - Implements **Release 1 Local Accounts** (`POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/me/orders` with cursor pagination) using `credentials: "same-origin"` for `HttpOnly` session cookies.
  - Preserves **Guest Checkout** with a 32-byte random base64url `X-Guest-Receipt-Token` header generated per guest checkout and retained across identical retries and `GET /api/v1/orders/{order_id}` verification (never placed in URLs).
  - Favorites, rewards, reorder, and promotions remain deferred out of Release 1.

---

## 1. Build the Offline Bundle (Windows PowerShell, macOS, or Linux — Zero Node Required!)

`frontend/dist/index.html` is gitignored (`dist/`) and rebuilt cleanly in < 1 second using Python 3.11+ stdlib only:

```powershell
# Windows 1 (Menard) — from repo root:
py -3 frontend\build.py
```
```bash
# macOS / Linux — from repo root:
python3 frontend/build.py
```
Expect:
```text
Built offline storefront bundle: ...\frontend\dist\index.html (...)
```

---

## 2. Mount in Menard's FastAPI Backend (`backend/`)

Serve the built single-file storefront from `GET /` on the same origin as `/api/v1/*` (so `HttpOnly` + `SameSite=Lax` session cookies work cleanly on both `127.0.0.1` and the Gate 4 private LAN IP without CORS headaches):

```python
from pathlib import Path
from fastapi import HTTPException
from fastapi.responses import FileResponse

STOREFRONT_INDEX = Path(__file__).resolve().parents[1] / "frontend" / "dist" / "index.html"

@app.get("/", include_in_schema=False)
def storefront():
    if not STOREFRONT_INDEX.is_file():
        raise HTTPException(503, "Run `python frontend/build.py` first.")
    return FileResponse(STOREFRONT_INDEX)
```

---

## 3. Run Automated Verification Tests

```bash
python3 -B -m unittest discover -s frontend/tests -v
```
This builds `frontend/dist/index.html`, verifies all 120 art entries exist with zero external CDN URLs, checks JS syntax with `node --check` (if Node is installed), and runs automated Node.js contract checks for Option B catalog normalization, checkout payload generation, `selected_options` rendering, and 32-byte base64url `X-Guest-Receipt-Token` generation.

---

## Defense Q&A
1. **Why does the storefront send zero-based option indices instead of prices?**
   So users cannot tamper with prices in browser DevTools—FastAPI always looks up authoritative `products.price_cents` and `products.options_json` surcharges in PostgreSQL.
2. **Why does the storefront send `X-Guest-Receipt-Token` in a header instead of the URL?**
   URLs leak into browser history and server access logs. Sending a 32-byte random token in a header lets FastAPI compare its SHA-256 hash against `pickup_orders.guest_receipt_token_hash` so only the guest who placed the order can view or retry it.
3. **Why does the storefront not store login tokens in `localStorage`?**
   FastAPI sets an `HttpOnly` cookie backed by `user_sessions.token_hash` in PostgreSQL. `HttpOnly` prevents JavaScript (including XSS) from reading the session token; the browser sends it automatically on same-origin requests (`credentials: "same-origin"`).

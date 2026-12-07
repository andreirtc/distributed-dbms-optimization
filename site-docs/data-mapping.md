# Synthetic Data Domain & Source-to-Table Mapping Proposal — Option B

> **Status:** **UPDATED TO OPTION B FOR TEAM & PROJECT-LEAD REVIEW (Gate 1 — Issue #3, aligned with Issue #15)**  
> **Owner:** Michell — **Windows 3 (Michell)** (coordinated with Ralph — Chromebook #6/#9, Menard — Windows 1 #2/#12, JC — Windows 2 #1/#14)  
> **Domain Policy (`AGENTS.md`):** Coffee shop & bakehouse with **reproducible, fixed-seed synthetic data**. Kaggle Instacart CSV files are **not** used. Synthetic records are clearly labeled (`is_synthetic = true`) and never represented as real customer transactions.

---

## 1. Release 1 vs. Deferred Data Domains (Per Issue #15)

| Domain | Scope / Gate | Option B Tables | Source of Truth / Provenance | Expected Scale (Gate 1 → Gate 3) |
|---|---|---|---|---|
| **1. Catalog & Options** | **Release 1 (Gate 1–2)** | `products` (`category` text, `options_json` JSONB, `presentation` JSONB) | Mapped from Ralph's approved `catalog.json` (29 flagship items → ~100–120 in Issue #9 batches). | Small & stable: 7 items (Gate 1 sample) → 29 → 120 products. |
| **2. Branches & Stock** | **Release 1 (Gate 1–2)** | `branches`, `branch_stock` | 3 branches (`sta-mesa`, `valenzuela`, `quezon-city`); initial stock seeded deterministically (`30` units/SKU in tiny fixture), decremented atomically on checkout. | `branches`: 3 rows; `branch_stock`: 21 (sample) → 87 → 360 rows. |
| **3. Local Accounts & Sessions** | **Release 1 (Gate 1–2)** | `users`, `user_sessions` | Local registration (`Argon2`/`bcrypt` password hash; never plaintext; zero cloud auth) OR seeded synthetic demo users (`is_synthetic = true`). Guest checkout works with `pickup_orders.user_id IS NULL`. | Tiny sample: 2 demo users; Gate 3: ~5K–50K synthetic users (enabling JC's customer order-history benchmark). |
| **4. Pickup Orders & Receipts** | **Release 1 (Gate 1–2)** | `pickup_orders`, `order_items` (`selected_options` JSONB) | Interactive checkout (`is_synthetic = false`) OR fixed-seed synthetic generator (`is_synthetic = true`). | **Primary Gate 3 scaling target:** 3 rows (Gate 1) → 100K → 1M+ rows. |
| **5. Deferred Post-Release 1 Features** | **Deferred (Not in `0001`)** | Favorites, loyalty/rewards, simulated payments ledger, inventory movements ledger, recipes, promotions | Explicitly excluded from Release 1 per Issue #15; require new reviewed Alembic migrations (`0002+`) if approved later. | N/A in Gate 1–2. |

---

## 2. Source-to-Table Mapping (Option B Aligned with Ralph's `catalog.json` & Menard's PR #12)

### 2.1 Catalog Fixture (`catalog.json` → `products`)

| Source Field (`catalog.json`) | Target Column (`products`) | Transformation & Validation Rule |
|---|---|---|
| `products[i].id` | `product_slug` | Unique non-empty slug (`spanish`, `seasalt`, `matcha`, `croissant`, `tiramisu`, etc.). |
| `categories[products[i].category]` | `category` | Plain lowercase text slug/label (`coffee`, `matcha-series`, `non-coffee`, `frappes`, `bakehouse`). No `categories` lookup table needed. |
| Array index `0..N-1` | `position` | Unique non-negative `smallint` preserving menu shelf order. |
| `products[i].name` | `name` | Non-empty display name. |
| `products[i].price` (PHP pesos) | `price_cents` | Multiply by `100` (`price * 100`, exact integer `> 0`). Example: `₱95` → `9500`. |
| `products[i].groups` joined with `catalog.options[group]` | `options_json` | JSONB object mapping each allowed group code to `{"label": ..., "multi": bool, "values": [[choice_label, surcharge_cents], ...]}` (surcharges converted to integer centavos `pesos * 100`). Pastries with `groups: []` (e.g., `tiramisu`) store `'{}'::jsonb`. |
| Remaining display keys in `products[i]` | `presentation` | JSONB object for storefront visuals/assets (excludes `id`, `category`, `name`, `price`, `groups`); defaults to `'{}'::jsonb`. |

### 2.2 Branches & Stock

| Source Field | Target Table.Column | Transformation & Validation Rule |
|---|---|---|
| Seeded branches (`sta-mesa`, `valenzuela`, `quezon-city`) | `branches.branch_code`, `.name`, `.position` | 3 branches at positions `0, 1, 2`. |
| `branches × products` | `branch_stock.branch_code`, `.product_slug`, `.quantity` | Explicit row per `(branch_code, product_slug)` with `quantity >= 0` (`30` initial units in small fixtures). |

### 2.3 Local Accounts & Sessions (`POST /api/v1/auth/*` → `users`, `user_sessions`)

| Source Event / Field | Target Table.Column | Transformation & Validation Rule |
|---|---|---|
| Registration email, password, full name | `users.user_id`, `.email`, `.password_hash`, `.full_name`, `.is_synthetic` | Generate `uuid4` (`uuid5` for synthetic fixtures); lowercase/trim `email`; hash password with Argon2 or bcrypt (never plaintext or SHA-256). |
| Login (`POST /api/v1/auth/login`) | `user_sessions.session_id`, `.user_id`, `.token_hash`, `.expires_at` | Generate 32-byte random cookie token (`secrets.token_urlsafe(32)`), store its 64-char SHA-256 hex digest in `token_hash`, set `HttpOnly; SameSite=Lax` cookie, enforce `expires_at > created_at`. |
| Logout (`POST /api/v1/auth/logout`) | `user_sessions` | Delete matching row by `token_hash` and clear cookie. |

### 2.4 Pickup Orders & Receipts (`POST /api/v1/orders` → `pickup_orders`, `order_items`)

| Source Event / Field | Target Table.Column | Transformation & Validation Rule |
|---|---|---|
| `request.order_id` (`uuid4` or deterministic `uuid5`) | `pickup_orders.order_id` | PK & idempotency key. Identical retry returns saved receipt; conflicting payload returns `409`. |
| Canonical JSON of request excluding `order_id` | `pickup_orders.request_hash` | 64-char lowercase SHA-256 hex digest. |
| Authenticated session user (server cookie) OR guest | `pickup_orders.user_id` | Resolved **only** from server-side `user_sessions` (never trusted from request body); `NULL` for guest checkout. |
| Guest receipt secret (`X-Guest-Receipt-Token` header, Option 1 agreed in PR #12) | `pickup_orders.guest_receipt_token_hash` | Nullable 64-char SHA-256 hex digest (`CHECK (guest_receipt_token_hash IS NULL OR length(guest_receipt_token_hash) = 64)`). Stored on interactive guest checkouts so guests can retrieve/retry only their own receipts without relying on `order_id` alone; `NULL` for logged-in user orders (and optional for synthetic history rows). |
| `request.branch` | `pickup_orders.branch_code` | Must exist in `branches(branch_code)`. |
| `request.slot` (`asap` = 0m, `30m` = 30m, `60m` = 60m) | `pickup_orders.created_at`, `pickup_orders.pickup_at` | **Single-Clock Rule (Codex P2 & Rei review):** For live checkout over LAN, compute **both** columns using Primary PostgreSQL's transaction clock (`now()` and `now() + make_interval(mins => :slot_minutes)` via `schema.models.pickup_order_timestamps`) so Windows 1 ↔ Windows 3 clock skew can never reject valid ASAP orders. For historical synthetic backfills, pass **both** columns explicitly from the same timestamp variable (`pickup_at = created_at + timedelta(minutes=slot_minutes)`). **Never** mix Python application time for `pickup_at` with `DEFAULT now()` for `created_at`. |
| Server-calculated sum of `quantity * unit_price_cents` | `pickup_orders.total_cents` | Computed server-side inside the checkout transaction from `products.price_cents` and `products.options_json`. |
| Fixture/generator vs. interactive demo | `pickup_orders.is_synthetic` | `true` for synthetic fixtures & Gate 3 loads; `false` for live interactive checkout. |
| 1-based line position (`1..L`), `product_slug`, `quantity` | `order_items.line_number`, `.product_slug`, `.product_name`, `.quantity`, `.unit_price_cents` | `line_number >= 1`; `quantity BETWEEN 1 AND 12`; snapshot `products.name` and server-calculated `unit_price_cents` (base + surcharges) at purchase time. |
| FastAPI-validated option selections | `order_items.selected_options` | JSONB snapshot of chosen option labels (e.g., `{"temperature": "Hot", "size": "Regular 12 oz", "toppings": ["Caramel drizzle", "Cookie crumble"]}` or `'{}'::jsonb` for uncustomized pastries). Hot drinks (`temperature = "Hot"`) must omit `"ice"`. |

---

## 3. Gate 1 Fixed-Seed Sample Fixture & Integrity-Check Contract

### 3.1 Tiny Option B SQL Fixture (`schema/fixtures/sample_pickup_seed.sql`)
- **2 synthetic demo users (`is_synthetic = true`):** `ana.demo@example.com` and `ben.demo@example.com` (using clearly marked synthetic Argon2id-formatted placeholder hashes — not usable real passwords) + **1 sample `user_sessions` row** for Ana.
- **3 branches:** `sta-mesa` (`Sta. Mesa`), `valenzuela` (`Valenzuela`), `quezon-city` (`Quezon City`).
- **7 representative products** across all 5 categories (`spanish`, `seasalt`, `matcha`, `chocolate`, `ube-frappe`, `croissant`, `tiramisu`) with embedded `options_json` JSONB (centavo surcharges matching Ralph's `catalog.json`; `tiramisu` has `{}`).
- **21 `branch_stock` rows** (`3 × 7`, starting at 30 minus exact order quantities).
- **3 deterministic synthetic pickup orders (`is_synthetic = true`):**
  1. **Order 1 (Logged-in user Ana, `sta-mesa`, `30m`):** 1× Iced `spanish` (`20000`) + 2× Warmed `croissant` (`9500 × 2`) = **`39000` cents (`₱390.00`)**.
  2. **Order 2 (Guest checkout `user_id IS NULL`, `valenzuela`, `asap`):** 1× Hot `matcha` with 2 toppings and **no `ice`** (`20000`) = **`20000` cents (`₱200.00`)**, with a synthetic 64-char `guest_receipt_token_hash` (while logged-in Orders 1 & 3 leave it `NULL`).
  3. **Order 3 (Logged-in user Ben, `quezon-city`, `60m`):** 1× `tiramisu` (`{}` options, `17500`) + 1× `ube-frappe` (`17500`) = **`35000` cents (`₱350.00`)**.
- **5 `order_items` rows** (`line_number` 1-based: 2 lines on Order 1, 1 line on Order 2, 2 lines on Order 3).

### 3.2 Read-Only Integrity Audit (`schema/scripts/verify_integrity.sql`)
All **6 checks** must report **`violations = 0`** after seeding, interactive checkout, or Gate 3 bulk loading:

| Check Name | What It Verifies |
|---|---|
| `receipt_total_or_missing_lines` | Every `pickup_orders` row has ≥ 1 `order_items` row and `total_cents = SUM(quantity * unit_price_cents)` using saved receipt prices. |
| `pickup_before_creation` | Zero orders with `pickup_at < created_at`. |
| `missing_or_negative_stock` | Every `(branch_code, product_slug)` pair exists in `branch_stock` with `quantity >= 0`. |
| `invalid_selected_options_json` | Every `order_items.selected_options` is a JSON object, and any selected option group key exists in the product's `options_json`. |
| `hot_drink_with_ice_option` | No line with `selected_options ->> 'temperature' = 'Hot'` also contains an `'ice'` key. |
| `non_hashed_or_blank_password` | Every `users.password_hash` starts with `$argon2` or `$2` (bcrypt) — catches accidental plaintext passwords. |

---

## 4. Gate 3 Bulk Synthetic Generation & Loading Rules (Preview Only — Not Executed Yet)

1. **Where bulk generation/loading runs:** **Windows 3 (Michell)** (Primary PostgreSQL node) or approved storage-rich staging — **never** on Chromebook (Ralph) or Windows 2 (JC), and **never** commit bulk CSVs or DB dumps to Git.
2. **Progressive scaling:** Tiny fixture → `100,000` synthetic orders → `1,000,000+` order items (with ~10K–50K synthetic users so JC's customer order-history query `WHERE user_id = ... ORDER BY created_at DESC` has realistic selectivity!).
3. **Parent-before-child streaming `COPY` order (only 6 tables!):**
   `users` → `branches` → `products` → `branch_stock` → `pickup_orders` → `order_items`.
4. **Realistic skew & fixed date ranges:** Skewed branch weights (`sta-mesa` 55%, `valenzuela` 27%, `quezon-city` 18%), realistic product popularity, and fixed deterministic timestamp spans (e.g., 6 months up to a documented `as_of` date so JC's benchmark queries stay repeatable on any day!).
5. **Post-load discipline:** Run `ANALYZE` and `schema/scripts/verify_integrity.sql` (`0` violations) before capturing JC's Gate 3 baseline plans.

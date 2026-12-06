# Synthetic Data Domain & Source-to-Table Mapping Proposal

> **Status:** **PROPOSAL FOR TEAM & PROJECT-LEAD REVIEW (Gate 1 — Issue #3)**  
> **Owner:** Michell — **Windows 3 (Michell)** (coordinated with Ralph — Chromebook #6/#9, Menard — Windows 1 #2, JC — Windows 2 #1)  
> **Domain Policy (`AGENTS.md`):** Coffee shop & bakehouse with **reproducible, fixed-seed synthetic data**. Kaggle Instacart CSV files are **not** used. Synthetic records are clearly labeled and never represented as real customer transactions.

---

## 1. Distinction Across All Seven Data Domains

Issue #3 requires clearly distinguishing each data category so the team agrees on **what enters Gate 2** vs. **what belongs to later approved migrations and Gate 3 scaling**:

| Domain | Tier / Gate | Tables | Source of Truth / Provenance | Expected Scale (Gate 1 → Gate 3) |
|---|---|---|---|---|
| **1. Catalog & Options** | **Tier 1 (Gate 1–2)** | `categories`, `products`, `option_groups`, `option_choices`, `product_option_groups` | Seeded from Ralph's approved `catalog.json` fixture (originally 29 flagship items; expanding to ~100–120 in batches under Issue #9). | Small & stable: 5 categories, 8 option groups, 22 choices, 29 → 120 products. |
| **2. Branch & Inventory** | **Tier 1 (Gate 1–2)** + Tier 2 ledger | `branches`, `branch_stock` *(Tier 1)*; `inventory_movements` *(Tier 2 proposed)* | Branches (`sta-mesa`, `valenzuela`, `quezon-city`) and initial stock (`30` units/SKU in tiny fixture) seeded deterministically; decremented atomically on checkout. | `branches`: 3 rows; `branch_stock`: 87 → 360 rows; `inventory_movements` *(Tier 2)* scales with orders + restocks. |
| **3. Pickup Orders & Receipts** | **Tier 1 (Gate 1–2)** | `pickup_orders`, `order_items`, `order_item_options` | Interactive guest pickup checkout (`is_synthetic = false`) OR fixed-seed synthetic generator (`is_synthetic = true`). | **Primary Gate 3 scaling target:** 3–10 rows (Gate 1) → 100K → 1M+ rows (Gate 3). |
| **4. Customer / Accounts** | **Tier 2 (Proposed Post-Gate 2)** | `customers`, `customer_favorites`, nullable `pickup_orders.customer_id` | Synthetic demo users with hashed passwords (Argon2/bcrypt; never plaintext) + `is_synthetic = true`. Guest pickup continues working with `customer_id IS NULL`. | Deferred until team approves account routes; e.g., 5K–50K synthetic customers in Gate 3 if approved. |
| **5. Payments (Simulated)** | **Tier 2 (Proposed Post-Gate 2)** | `payments` | Simulated payment records (`pay_at_pickup`, `demo_card`, `demo_ewallet`); **no real payment gateway**. Prototype defaults to pay-at-pickup. | Deferred until approved; 1:1 (or 1:N with retries/refunds) with orders. |
| **6. Loyalty / Rewards** | **Tier 2 (Proposed Post-Gate 2)** | `loyalty_ledger` *(plus optional `promotions` & `recipes` if approved later per `WEBSITE_DESIGN_BRIEF.md`)* | Append-only synthetic points earn/redeem ledger linked to `customers` and `pickup_orders`. | Deferred until accounts + rewards rules are approved. |
| **7. Synthetic History** | **Gate 1 tiny fixture → Gate 3 bulk** | Primarily `pickup_orders`, `order_items`, `order_item_options` (+ approved Tier 2 ledgers) | Deterministic seeded Python generator (`--seed 20261128` for Gate 1 fixture; streaming `COPY` loader in Gate 3 run on **Windows 3 (Michell)**). | Progressive steps: Tiny (3–10 orders) → 100K → 1M+ rows after measuring disk, WAL, and timings. |

---

## 2. Source-to-Table Mapping (Aligned with Ralph's PR #8 Prototype)

This mapping aligns Michell's proposed `schema/` migrations directly with Ralph's working local pickup prototype (`experiments/kro-local/catalog.json`, `db.py`, `pickup_fixture.py`, `main.py`).

### 2.1 Catalog & Option Fixture (`catalog.json` → Tier 1 Tables)

| Source Field (`catalog.json` / Seed) | Target Table.Column | Transformation & Validation Rule |
|---|---|---|
| `categories[index]` (array index `0..4` & string name) | `categories.id`, `categories.name`, `categories.position` | Index `0..4` maps to `id` and `position`; string maps to `name` (`Coffee`, `Matcha Series`, `Non-Coffee`, `Frappés`, `Bakehouse`). |
| `products[index].id` | `products.slug` | Must be unique non-empty slug (e.g., `spanish`, `croissant`, `tiramisu`). |
| `products[index].category` | `products.category` | Must match an existing `categories.id` (`FK -> categories(id)`). |
| Array index `0..N-1` of `products` | `products.position` | Unique non-negative `smallint` preserving menu order. |
| `products[index].name` | `products.name` | Non-empty display name. |
| `products[index].price` (whole PHP pesos) | `products.price_cents` | Multiply by `100` (`price * 100`, integer `> 0`). Example: `₱95` → `9500`. |
| Remaining display keys in `products[index]` | `products.presentation` | Stored as `JSONB` (visual assets/specs only; excludes `id`, `category`, `name`, `price`, `groups`). |
| `options.<group_code>` key, `.label`, `.multi` | `option_groups.code`, `.label`, `.multiple` | `multi` defaults to `false` when omitted (`toppings` is `true`). |
| `options.<group_code>.values[idx]` (`[label, peso_surcharge]`) | `option_choices.group_code`, `.choice_number`, `.label`, `.surcharge_cents` | `idx` (`0..k`) → `choice_number`; `peso_surcharge * 100` → `surcharge_cents` (`>= 0`). |
| `products[i].groups[pos]` | `product_option_groups.product_slug`, `.group_code`, `.position` | Preserves allowed groups per product and studio ordering (`0..m`). Zero rows allowed for non-customizable pastries (e.g., `tiramisu`). |

### 2.2 Branches & Initial Stock

| Source Field | Target Table.Column | Transformation & Validation Rule |
|---|---|---|
| Seeded branch list (`sta-mesa`, `valenzuela`, `quezon-city`) | `branches.code`, `branches.name`, `branches.position` | 3 initial branches (`Sta. Mesa`, `Valenzuela`, `Quezon City`) at positions `0, 1, 2`. |
| Cartesian product `branches × products` | `branch_stock.branch_code`, `.product_slug`, `.quantity` | Every `(branch, product)` pair has an explicit stock row (default `30` in Gate 1 tiny fixture; `quantity >= 0`). |

### 2.3 Pickup Order Payload & Fixed-Seed Generator (`pickup_fixture.py` / `POST /api/v1/orders`)

| Source Event / Field | Target Table.Column | Transformation & Validation Rule |
|---|---|---|
| `request.order_id` (`uuid5` in fixture or `uuid4` in storefront) | `pickup_orders.order_id` | Primary key & idempotency token. Identical retry returns existing receipt; differing payload returns HTTP `409`. |
| Canonical JSON of request excluding `order_id` | `pickup_orders.request_hash` | `SHA-256` lowercase hex digest (`length = 64`). |
| `request.branch` | `pickup_orders.branch_code` | Must exist in `branches(code)`. |
| `request.slot` (`asap`, `30m`, `60m`) | `pickup_orders.pickup_at` | `created_at + INTERVAL '0 / 30 / 60 minutes'`; PostgreSQL enforces `CHECK (pickup_at >= created_at)`. |
| Sum of `order_items.quantity * unit_price_cents` | `pickup_orders.total_cents` | Computed server-side inside transaction (never trusted from client). |
| Fixture/generator vs. live interactive order | `pickup_orders.is_synthetic` | `true` for fixed-seed fixtures & Gate 3 bulk history; `false` for live demo orders. |
| Line index `0..L-1`, `product_id`, `quantity` | `order_items.line_number`, `.product_slug`, `.quantity` | `quantity BETWEEN 1 AND 12`; line snapshots `products.name` → `product_name` and `base + surcharges` → `unit_price_cents`. |
| Validated `item.options` | `order_item_options(order_id, line_number, group_code, choice_number, choice_label, surcharge_cents)` | Hot drinks (`temperature = 1`) omit `ice`. Single-select groups allow at most 1 choice. Snapshots `choice_label` and `surcharge_cents` at purchase time. |

---

## 3. Fixed-Seed Sample Fixture & Integrity-Check Contract (Coordinated with Ralph)

### 3.1 Gate 1 Tiny SQL Fixture (`schema/fixtures/sample_pickup_seed.sql`)
To verify the Alembic migration on **Windows 3 (Michell)** independently of the HTTP layer while staying 100% compatible with Ralph's `catalog.json` and `pickup_fixture.py`:

- **Catalog slice:** All **5 categories** (`0..4`), all **8 option groups** and **22 option choices** (exact labels and centavo surcharges from Ralph's `catalog.json`), and **7 representative products** covering every category and edge case:
  1. `spanish` (Coffee — 6 option groups including `temperature` + `ice`)
  2. `seasalt` (Coffee — 7 option groups including multi-select `toppings`)
  3. `matcha` (Matcha Series — hot/iced + toppings)
  4. `chocolate` (Non-Coffee — hot/iced + toppings)
  5. `ube-frappe` (Frappés — no `temperature`/`ice`)
  6. `croissant` (Bakehouse — single `serving` group)
  7. `tiramisu` (Bakehouse — **0 option groups**, testing uncustomized pastries)
- **Branches & Stock:** All **3 branches** (`sta-mesa`, `valenzuela`, `quezon-city`) × 7 products = **21 `branch_stock` rows** (starting from 30 units, decremented by the exact synthetic order quantities below).
- **3 Deterministic Synthetic Orders (`is_synthetic = true`, fixed Gate 1 SQL fixture UUIDs `11111111-2026-4112-8001-000000000001..003`):**
  *(For standalone SQL verification on `coffee_db`; in Gate 2 HTTP testing, Ralph's `pickup_fixture.py --seed 20261128 --orders 8` generates `uuid5` order requests against the same schema.)*
  - **Order 1 (`sta-mesa`, `11111111-2026-4112-8001-000000000001`):** 1× Iced `spanish` (Upsize `+2500`, Oat milk `+2500`, Extra shot `+3500`, Regular ice, 100% → `20000` cents) + 2× `croissant` (Warmed → `9500` × 2 = `19000` cents) = **`39000` cents (`₱390.00`)**.
  - **Order 2 (`valenzuela`, `11111111-2026-4112-8001-000000000002`):** 1× Hot `matcha` (`temperature = 1`, **no `ice` option**, Regular 12 oz, Whole milk, 50%, Caramel drizzle `+2000`, Cookie crumble `+2500` → `20000` cents) = **`20000` cents (`₱200.00`)** — validates both multi-select toppings and the hot-drink-no-ice rule.
  - **Order 3 (`quezon-city`, `11111111-2026-4112-8001-000000000003`):** 1× `tiramisu` (0 options → `17500` cents) + 1× `ube-frappe` (Regular 12 oz, Soy milk `+2000`, 100% → `17500` cents) = **`35000` cents (`₱350.00`)**.

> When Ralph's 8-order fixture (`pickup_fixture.py --seed 20261128 --orders 8`) runs against the approved Gate 2 FastAPI server on `coffee_db`, all 29 products from `catalog.json` will be seeded and validated by the same integrity SQL checks.

### 3.2 Shared Integrity-Check Contract (`schema/scripts/verify_integrity.sql`)
Every check below is **read-only** and must return **`0` violations** after seeding, interactive checkout, or Gate 3 bulk loading:

| Check Name | What It Verifies | Aligned With |
|---|---|---|
| `receipt_total_or_missing_lines` | Every `pickup_orders` row has at least 1 `order_items` row and `total_cents = SUM(quantity * unit_price_cents)` (using **saved receipt prices**, not live menu prices). | Ralph `verify_pickup_integrity.sql` |
| `pickup_before_creation` | Zero orders where `pickup_at < created_at`. | Ralph + DDL `CHECK` |
| `option_not_allowed_for_product` | Every selected `order_item_options.group_code` is permitted for that line's `product_slug` in `product_option_groups`. | Ralph `verify_pickup_integrity.sql` |
| `multiple_choices_in_single_select_group` | No order line selects > 1 choice from an `option_groups` where `multiple = false`. | Ralph `verify_pickup_integrity.sql` |
| `missing_or_negative_stock` | Every `(branch, product)` pair exists in `branch_stock` with `quantity >= 0`. | Ralph `verify_pickup_integrity.sql` |
| `hot_drink_with_ice_option` | No order line with `temperature = 1` (`Hot`) also records an `ice` choice. | Ralph `checkout.py` business rule |

---

## 4. Gate 3 Bulk Synthetic Generation & Loading Rules (Preview Only — Not Executed Yet)

1. **Where bulk generation/loading runs:** **Windows 3 (Michell)** (Primary PostgreSQL node) or approved storage-rich staging — **never** store bulk datasets on Chromebook (Ralph) or Windows 2 (JC), and **never** commit generated bulk CSVs/dumps to Git.
2. **Progressive scaling steps:** Tiny Gate 1 fixture → `100,000` synthetic orders → `1,000,000+` order items/options (only after recording disk usage, WAL growth, load duration, and passing all 6 integrity checks at each step).
3. **Realistic skewed distributions (for meaningful JC benchmarks):**
   - Branch skew (e.g., `sta-mesa` 55%, `valenzuela` 27%, `quezon-city` 18%, matching `pickup_fixture.py`).
   - Product popularity skew (best-sellers like `spanish`, `seasalt`, `croissant` ordered more frequently than niche items).
   - Realistic time-series spread across months with morning/afternoon coffee-shop peak hours (enabling real time-range and branch-filtering SQL queries for JC's `EXPLAIN (ANALYZE, BUFFERS)` tests).
4. **Parent-before-child streaming `COPY` order:**
   `categories` → `option_groups` → `option_choices` → `products` → `product_option_groups` → `branches` → `branch_stock` → `pickup_orders` → `order_items` → `order_item_options`.
5. **Reproducibility:** Pin the seed and generator commit hash; mark all bulk historical rows `is_synthetic = true`; record row counts and run `verify_integrity.sql` after every batch commit.

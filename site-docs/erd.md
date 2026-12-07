# Entity-Relationship Diagram (ERD) & Schema Proposal — Option B (Coffee Shop & Bakehouse DBMS)

> **Status:** **UPDATED TO OPTION B FOR TEAM & PROJECT-LEAD REVIEW (Gate 1 — Issue #3, aligned with Issue #15)**  
> **Author / Primary DB Admin:** Michell — **Windows 3 (Michell)**  
> **Reviewers Required:** Project Lead / JC (#1 / #14), Menard (#2 / #12), Rei (#4 / #10), Diane (#5 / #13), Ralph (#6 / #8 / #9), and Repo Lead (`andreirtc` — #15)  
> **Important Rule (`AGENTS.md`):** This schema is **not** locked or deployed to any shared database until all six members review it alongside Menard's updated API contract (#12) and JC's updated benchmark workloads (#14), and the project lead approves it.

---

## 1. Why Option B (6 Core Tables + `user_sessions`) Instead of 10 Tables?

Following our professor's guidance to **avoid unnecessary over-normalization** and the team decision recorded in **[Issue #15](https://github.com/andreirtc/distributed-dbms-optimization/issues/15)** (`site-docs/learn/02-option-b-schema-and-sql.md`), PR #11 has been simplified from 10 tables to **Option B (7 tables total: 6 core domain tables + 1 local `user_sessions` table)**:

- **Removed 5 extra lookup/junction tables:** `categories`, `option_groups`, `option_choices`, `product_option_groups`, and `order_item_options`.
- **Moved flexible drink/pastry options into PostgreSQL `JSONB`:**
  - `products.options_json` stores allowed option groups, choices, and centavo surcharges per product.
  - `order_items.selected_options` stores the immutable snapshot of options chosen at purchase time.
  - `products.category` is a plain `text` column (`'coffee'`, `'matcha-series'`, `'non-coffee'`, `'frappes'`, `'bakehouse'`) — avoiding an extra join on catalog/category filters.
- **Added Release 1 Local Accounts (while preserving Guest Checkout):**
  - `users` supports local `register`, `login/logout`, and **My Order History** (`WHERE user_id = <logged-in user>`).
  - `user_sessions` supports local `HttpOnly` cookie authentication without any cloud auth provider.
  - `pickup_orders.user_id` is **nullable** (`NULL` = guest pickup checkout still works end-to-end).
- **Explicit Tradeoff (Defense-Ready):**
  - *Benefits:* Fewer joins on catalog/receipt queries, faster bulk synthetic loading (`COPY` in Gate 3), simpler logical replication across 3 laptops in Gate 4, and easier for every teammate to explain clearly in defense.
  - *Tradeoff:* Because options live inside `JSONB` rather than normalized lookup tables, **FastAPI** validates requested drink/pastry choices against `products.options_json` in Python before saving, while PostgreSQL enforces structural `jsonb_typeof(...) = 'object'` checks and read-only SQL audits verify order integrity.

### Key Review Decisions Incorporated (Including Feedback from Rei, Codex & Issue #15)

| ID | Decision | Rationale | Coordinate With |
|---|---|---|---|
| **R1** | **Option B 7-table schema** (`users`, `user_sessions`, `branches`, `products`, `branch_stock`, `pickup_orders`, `order_items`) | Follows professor guidance against over-normalization and aligns exact column names (`branch_code`, `product_slug`, `options_json`, `selected_options`, nullable `user_id`, `line_number >= 1`) with Issue #15, Module 02, PR #12, and PR #14. | All 6 members (#15) |
| **R2** | **`CHECK (pickup_at >= created_at)` + Single-Clock Rule** *(Codex P2 & Rei review)* | Prevents invalid timestamps at the DB layer **without** rejecting valid ASAP orders over an offline LAN: live checkout MUST compute both `created_at` and `pickup_at` from **Primary PostgreSQL's single transaction clock** (`now()` and `now() + make_interval(mins => :slot_minutes)` via `schema.models.pickup_order_timestamps`), never mixing Windows 1 Python time with Windows 3 `DEFAULT now()`. Synthetic backfills pass both timestamps explicitly from one variable. | Menard (#12), Ralph (#8/#9), Rei (#10) |
| **R3** | **`is_synthetic boolean NOT NULL DEFAULT false`** on `users` and `pickup_orders` | Enforces `AGENTS.md` Rule 8 provenance labeling so synthetic fixtures and Gate 3 bulk datasets are clearly distinguished from interactive demo records. | Ralph (#6/#9), JC (#14) |
| **R4** | **`ON DELETE RESTRICT` on domain/history FKs** (`ON DELETE CASCADE` only on ephemeral `user_sessions`) | Protects historical receipts, customers with orders, branches, and products from accidental deletion; deleting a user cleans up only transient login sessions if no orders exist. | Menard (#12), Rei (#10) |
| **R5** | **Defer secondary composite benchmark indexes to Gate 3** | Migration `0001` keeps PKs & `UNIQUE` constraints only so JC (#14) can measure genuine unindexed sequential-scan baselines (`EXPLAIN (ANALYZE, BUFFERS)`) before applying reviewed Gate 3 index migrations (e.g., `pickup_orders(user_id, created_at)` and `pickup_orders(branch_code, created_at)`). | JC (#14) |
| **R6** | **Gate 4 Logical Replication Readiness** *(Rei PR #11 & PR #14 reviews)* | Every table has an explicit `PRIMARY KEY` and **zero `SERIAL`/`IDENTITY` sequences** (no sequence drift). Gate 4 publication uses an **explicit 6-table list** (`users, branches, products, branch_stock, pickup_orders, order_items`) — strictly **excluding `alembic_version`** and keeping `user_sessions` Primary-only. | Rei (#10), Diane (#13) |

---

## 2. Mermaid ERD — Option B Release 1 Schema (Migration `0001`)

```mermaid
erDiagram
    users ||--o{ user_sessions : "authenticates_via"
    users ||--o{ pickup_orders : "places (user_id nullable for guests)"
    branches ||--o{ branch_stock : "holds"
    products ||--o{ branch_stock : "stocked_at"
    branches ||--o{ pickup_orders : "fulfills"
    pickup_orders ||--|{ order_items : "contains"
    products ||--o{ order_items : "ordered_as"

    users {
        uuid user_id PK "Release 1 local account ID"
        text email UK "NOT NULL (unique login email)"
        text password_hash "NOT NULL (Argon2/bcrypt hash, len >= 20)"
        text full_name "NOT NULL"
        boolean is_synthetic "NOT NULL, DEFAULT false"
        timestamptz created_at "NOT NULL, DEFAULT now()"
    }

    user_sessions {
        uuid session_id PK "Primary-only local HttpOnly session"
        uuid user_id FK "NOT NULL -> users.user_id (ON DELETE CASCADE)"
        text token_hash UK "NOT NULL, length = 64 (SHA-256 of cookie token)"
        timestamptz expires_at "NOT NULL, > created_at"
        timestamptz created_at "NOT NULL, DEFAULT now()"
    }

    branches {
        text branch_code PK "e.g. sta-mesa, valenzuela, quezon-city"
        text name "NOT NULL"
        smallint position UK "NOT NULL, >= 0"
    }

    products {
        text product_slug PK "Stable menu slug (e.g. spanish, croissant)"
        text category "NOT NULL (coffee, matcha-series, bakehouse, ...)"
        smallint position UK "NOT NULL, >= 0"
        text name "NOT NULL"
        integer price_cents "NOT NULL, > 0 (integer centavos)"
        jsonb options_json "NOT NULL, DEFAULT '{}' (allowed options & surcharges)"
        jsonb presentation "NOT NULL, DEFAULT '{}' (storefront visual metadata)"
    }

    branch_stock {
        text branch_code PK,FK "-> branches.branch_code (ON DELETE RESTRICT)"
        text product_slug PK,FK "-> products.product_slug (ON DELETE RESTRICT)"
        integer quantity "NOT NULL, >= 0 (row-locked via FOR UPDATE)"
    }

    pickup_orders {
        uuid order_id PK "Client-supplied idempotency UUID"
        text request_hash "NOT NULL, length = 64 (SHA-256 hex)"
        uuid user_id FK "NULLABLE -> users.user_id (NULL = guest)"
        text guest_receipt_token_hash "NULLABLE, length = 64 (SHA-256 of X-Guest-Receipt-Token)"
        text branch_code FK "NOT NULL -> branches.branch_code"
        timestamptz pickup_at "NOT NULL, >= created_at (single-clock rule)"
        bigint total_cents "NOT NULL, >= 0 (centavos)"
        boolean is_synthetic "NOT NULL, DEFAULT false"
        timestamptz created_at "NOT NULL, DEFAULT now()"
    }

    order_items {
        uuid order_id PK,FK "-> pickup_orders.order_id (ON DELETE RESTRICT)"
        smallint line_number PK ">= 1 (1-based receipt line)"
        text product_slug FK "NOT NULL -> products.product_slug"
        text product_name "NOT NULL (purchase-time snapshot)"
        smallint quantity "NOT NULL, 1..12"
        integer unit_price_cents "NOT NULL, > 0 (base + surcharges snapshot)"
        jsonb selected_options "NOT NULL, DEFAULT '{}' (chosen options snapshot)"
    }
```

### Explicitly Deferred Beyond Release 1 (Per Issue #15)
Favorites (`customer_favorites`), loyalty/rewards (`loyalty_ledger`), simulated payment events (`payments`), inventory movement ledgers (`inventory_movements`), ingredient recipes, and promotions are **explicitly deferred** out of Release 1 and are **not** created in Migration `0001`. Any future extension requires a new reviewed Alembic migration (`0002+`).

---

## 3. Option B Data Dictionary (Migration `0001` — 7 Tables)

### 3.1 `users` *(Release 1 Local Accounts Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `user_id` | `uuid` | `PRIMARY KEY` | UUID avoids sequence drift across replicas in Gate 4. |
| `email` | `text` | `NOT NULL`, `UNIQUE`, `CHECK (length(trim(email)) > 0)` | Normalized lowercase by FastAPI; never shared with any cloud auth service. |
| `password_hash` | `text` | `NOT NULL`, `CHECK (length(password_hash) >= 20)` | Argon2 or bcrypt salted hash only; **never plaintext or raw SHA-256**. |
| `full_name` | `text` | `NOT NULL`, `CHECK (length(trim(full_name)) > 0)` | Customer display name. |
| `is_synthetic` | `boolean` | `NOT NULL`, `DEFAULT false` | `true` for seeded demo/benchmark accounts; `false` for manual registration. |
| `created_at` | `timestamptz` | `NOT NULL`, `DEFAULT now()` | UTC-aware registration timestamp. |

### 3.2 `user_sessions` *(Release 1 Local Cookie Auth — Primary-Only)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `session_id` | `uuid` | `PRIMARY KEY` | Unique session record ID. |
| `user_id` | `uuid` | `NOT NULL`, `FK -> users(user_id) ON DELETE CASCADE` | Owning user; cleared automatically if a user without orders is removed. |
| `token_hash` | `text` | `NOT NULL`, `UNIQUE`, `CHECK (length(token_hash) = 64)` | SHA-256 hex digest of the random `HttpOnly` session cookie token. |
| `expires_at` | `timestamptz` | `NOT NULL`, `CHECK (expires_at > created_at)` | Session expiration timestamp. |
| `created_at` | `timestamptz` | `NOT NULL`, `DEFAULT now()` | Login timestamp. |

> **Gate 4 Note:** Auth/session writes and checks always hit **Primary (Windows 3 — Michell)**; `user_sessions` is excluded from logical replication so transient cookies don't create unnecessary replica write traffic.

### 3.3 `branches` *(Branch Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `branch_code` | `text` | `PRIMARY KEY` | Stable slug (`sta-mesa`, `valenzuela`, `quezon-city`). |
| `name` | `text` | `NOT NULL` | Display name (`Sta. Mesa`, `Valenzuela`, `Quezon City`). |
| `position` | `smallint` | `NOT NULL`, `UNIQUE`, `CHECK (position >= 0)` | Deterministic branch display order. |

### 3.4 `products` *(Catalog Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `product_slug` | `text` | `PRIMARY KEY` | Stable product ID (`spanish`, `croissant`, `tiramisu`, etc.). |
| `category` | `text` | `NOT NULL`, `CHECK (length(trim(category)) > 0)` | Plain text category (`coffee`, `matcha-series`, `non-coffee`, `frappes`, `bakehouse`) — no join needed for category filters. |
| `position` | `smallint` | `NOT NULL`, `UNIQUE`, `CHECK (position >= 0)` | Menu shelf order (`0..28` initially, expandable to `0..119`). |
| `name` | `text` | `NOT NULL` | Current menu display name. |
| `price_cents` | `integer` | `NOT NULL`, `CHECK (price_cents > 0)` | Base price in exact integer centavos (`₱95` = `9500`). |
| `options_json` | `jsonb` | `NOT NULL`, `DEFAULT '{}'::jsonb`, `CHECK (jsonb_typeof(options_json) = 'object')` | Allowed customization groups, choices, and centavo surcharges (empty `{}` for non-customizable pastries like `tiramisu`). |
| `presentation` | `jsonb` | `NOT NULL`, `DEFAULT '{}'::jsonb`, `CHECK (jsonb_typeof(presentation) = 'object')` | Storefront visual/cutout metadata (images, descriptions); never used for pricing or joins. |

### 3.5 `branch_stock` *(Inventory Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `branch_code` | `text` | `PRIMARY KEY (part 1)`, `FK -> branches(branch_code) ON DELETE RESTRICT` | Branch holding the stock. |
| `product_slug` | `text` | `PRIMARY KEY (part 2)`, `FK -> products(product_slug) ON DELETE RESTRICT` | Product stocked at the branch. |
| `quantity` | `integer` | `NOT NULL`, `CHECK (quantity >= 0)` | Live inventory balance; locked with `SELECT ... FOR UPDATE ORDER BY product_slug` during checkout to prevent overselling and deadlocks. |

### 3.6 `pickup_orders` *(Order & Receipt Header Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `order_id` | `uuid` | `PRIMARY KEY` | Client-supplied idempotency UUID. |
| `request_hash` | `text` | `NOT NULL`, `CHECK (length(request_hash) = 64)` | Canonical SHA-256 hex digest detecting conflicting payload reuse (`409 Conflict`). |
| `user_id` | `uuid` | `NULLABLE`, `FK -> users(user_id) ON DELETE RESTRICT` | Logged-in owner (`GET /api/v1/me/orders`) or `NULL` for guest checkout. |
| `guest_receipt_token_hash` | `text` | `NULLABLE`, `CHECK (guest_receipt_token_hash IS NULL OR length(guest_receipt_token_hash) = 64)` | SHA-256 hex digest of Menard's `X-Guest-Receipt-Token` header so guests can securely retrieve/retry only their own receipts without exposing receipts by UUID alone. Account orders and synthetic fixtures may leave it `NULL`. |
| `branch_code` | `text` | `NOT NULL`, `FK -> branches(branch_code) ON DELETE RESTRICT` | Pickup branch. |
| `pickup_at` | `timestamptz` | `NOT NULL`, `CHECK (pickup_at >= created_at)` | Derived from the **same clock** as `created_at` (see R2 single-clock rule). |
| `total_cents` | `bigint` | `NOT NULL`, `CHECK (total_cents >= 0)` | Server-computed order total in centavos (`bigint` prevents 32-bit overflow). |
| `is_synthetic` | `boolean` | `NOT NULL`, `DEFAULT false` | `true` for fixtures & Gate 3 synthetic loads; `false` for live demo orders. |
| `created_at` | `timestamptz` | `NOT NULL`, `DEFAULT now()` | UTC-aware order creation timestamp. |

### 3.7 `order_items` *(Order Line Items Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `order_id` | `uuid` | `PRIMARY KEY (part 1)`, `FK -> pickup_orders(order_id) ON DELETE RESTRICT` | Parent pickup order. |
| `line_number` | `smallint` | `PRIMARY KEY (part 2)`, `CHECK (line_number >= 1)` | 1-based receipt line number (`1, 2, ...`). |
| `product_slug` | `text` | `NOT NULL`, `FK -> products(product_slug) ON DELETE RESTRICT` | Catalog reference for FK integrity and analytics. |
| `product_name` | `text` | `NOT NULL` | **Intentional snapshot:** product name at purchase time. |
| `quantity` | `smallint` | `NOT NULL`, `CHECK (quantity BETWEEN 1 AND 12)` | Units on this receipt line. |
| `unit_price_cents` | `integer` | `NOT NULL`, `CHECK (unit_price_cents > 0)` | **Intentional snapshot:** base price + option surcharges at purchase time. |
| `selected_options` | `jsonb` | `NOT NULL`, `DEFAULT '{}'::jsonb`, `CHECK (jsonb_typeof(selected_options) = 'object')` | **Intentional snapshot:** chosen customization labels/values at purchase time (e.g., `{"temperature": "Hot", "size": "Regular 12 oz", "toppings": ["Caramel drizzle", "Cookie crumble"]}`). |

---

## 4. Pragmatic Normalization Analysis (1NF, 2NF, 3NF) & Intentional Denormalization

### Where Option B Stays Normalized
- **Core Entities Separated Cleanly:** `users`, `branches`, `products`, `branch_stock`, `pickup_orders`, and `order_items` each model one distinct business concept with explicit primary keys and foreign keys.
- **No Partial Dependencies (2NF on Composite Keys):**
  - `branch_stock(branch_code, product_slug)` → `quantity` depends on *both* the branch and the product.
  - `order_items(order_id, line_number)` → `product_slug`, `product_name`, `quantity`, `unit_price_cents`, and `selected_options` depend on *both* the order and line number.
- **No Transitive Dependencies Across Operational Lookups (3NF):**
  - Branch display names live only in `branches(branch_code, name)`, not repeated on `pickup_orders` or `branch_stock`.
  - Customer email/name live only in `users`, not repeated on every `pickup_orders` row.

### Four Intentional, Documented Denormalization / Pragmatic Choices
1. **Semi-Structured Options in `JSONB` (`products.options_json`, `order_items.selected_options`):**
   - *Why:* Per professor guidance, normalizing drink/pastry modifiers into 4 extra tables (`option_groups`, `option_choices`, `product_option_groups`, `order_item_options`) adds join complexity and migration overhead without helping our core DBMS benchmarking/replication goals.
   - *Safeguard:* PostgreSQL verifies `jsonb_typeof(...) = 'object'`; FastAPI validates allowed options and computes prices server-side against `products.options_json`; `schema/scripts/verify_integrity.sql` checks JSONB structure and hot-drink ice rules.
2. **Plain Text `products.category`:**
   - *Why:* Avoids an extra 5-row `categories` join for every catalog query and simplifies JC's Scenario 3 benchmark query.
3. **Historical Receipt Snapshots (`order_items.product_name`, `order_items.unit_price_cents`, `order_items.selected_options`):**
   - *Why:* Menu prices and product names change over time; snapshotting purchase-time values guarantees past receipts remain financially accurate.
4. **Materialized `pickup_orders.total_cents` & Lockable `branch_stock.quantity`:**
   - *Why:* Fast receipt display (`total_cents`, verified against `SUM(quantity * unit_price_cents)`) and atomic row-level checkout locking (`SELECT ... FOR UPDATE ORDER BY product_slug` on `branch_stock`).

---

## 5. Referential Integrity, Offline-LAN Clock Safety & Gate 4 Replication Readiness

| Rule | Enforcement Layer | Why Here? |
|---|---|---|
| Valid user, branch, product, order references | PostgreSQL `FOREIGN KEY ... ON DELETE RESTRICT` (`CASCADE` on `user_sessions` only) | Cannot be bypassed by any client or bulk loader; protects financial/order history. |
| Positive prices (`> 0`), non-negative stock/totals (`>= 0`), `quantity BETWEEN 1 AND 12`, `line_number >= 1`, 64-char SHA-256 hashes, JSON object checks | PostgreSQL `CHECK` constraints | Fast single-row invariants enforced unconditionally on every `INSERT`/`UPDATE`. |
| **ASAP pickup timestamp safety across LAN laptops (R2)** | PostgreSQL `CHECK (pickup_at >= created_at)` **+** single-clock SQL (`now()` + `make_interval(mins => :mins)`) | Eliminates clock-skew rejections between Windows 1 (Menard) and Windows 3 (Michell) on an offline LAN without internet NTP sync. |
| No overselling + deadlock prevention | Checkout transaction (`SELECT ... FROM branch_stock ... ORDER BY product_slug FOR UPDATE`) | Deterministic lock order across concurrent transactions. |
| Idempotent checkout retries | PK `ON CONFLICT (order_id) DO NOTHING` + `request_hash` check | Duplicate submissions return the exact receipt without double-deducting stock. |
| Gate 4 logical replication safety | Explicit PKs on all 7 tables, **zero sequences**, and explicit 6-table `CREATE PUBLICATION` **excluding `alembic_version` and `user_sessions`** | Prevents `alembic_version` PK collisions during Replica-first DDL rollouts and avoids sequence drift. |

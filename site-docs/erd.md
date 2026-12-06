# Entity-Relationship Diagram (ERD) & Normalization Proposal — Coffee Shop & Bakehouse DBMS

> **Status:** **PROPOSAL FOR TEAM & PROJECT-LEAD REVIEW (Gate 1 — Issue #3)**  
> **Author / Primary DB Admin:** Michell — **Windows 3 (Michell)**  
> **Reviewers Required:** Project Lead / JC (#1), Menard (#2), Rei (#4), Diane (#5), Ralph (#6 / #8)  
> **Important Rule (`AGENTS.md`):** This schema is **not** locked or deployed to any shared node until all six members review it alongside Menard's API contract (#2) and the project lead approves it.

---

## 1. Design Strategy & Review Decisions

To align with Ralph's working 29-product local pickup prototype in [PR #8](https://github.com/andreirtc/distributed-dbms-optimization/pull/8) (`experiments/kro-local/`) and Issue #3's scope (*"Cover the pickup flow first and label any proposed account, payment, loyalty, or history extensions"*), this proposal separates the schema into two explicit tiers:

- **Tier 1 — Core Pickup Schema (Migration `0001`, Gate 1–2):** 10 tables covering the full end-to-end guest pickup flow (catalog browsing/search, customization options, branch availability, transactional stock deduction, idempotent checkout, and immutable receipts).
- **Tier 2 — Proposed Future Extensions (Migrations `0002+`, Post-Gate 2):** 5 clearly labeled extension tables (plus an optional nullable FK on `pickup_orders`) for customer accounts, favorites, simulated payments, inventory movement ledger, and loyalty points.

### Key Items Highlighted for Group Review

| # | Proposal Item | Rationale | Team Coordination |
|---|---|---|---|
| **R1** | Add normalized **`categories`** lookup table (`0..4`) with FK from `products.category` | In PR #8, `products.category` is a bare `smallint` with no parent table. Adding `categories` enforces referential integrity and 3NF while preserving the exact `0..4` IDs in Ralph's `catalog.json`. | Confirm with Ralph (#6/#9) & Menard (#2) |
| **R2** | Enforce `CHECK (pickup_at >= created_at)` directly on `pickup_orders` | Promotes one of Ralph's read-only audit rules into an active PostgreSQL DDL constraint so invalid pickup timestamps cannot be committed. | Confirm with Menard (#2) & Ralph (#6) |
| **R3** | Add `is_synthetic boolean NOT NULL DEFAULT false` on `pickup_orders` | Enforces `AGENTS.md` Rule 8 provenance labeling directly on transactional rows so synthetic fixtures/Gate 3 loads are distinguishable from interactive demo checkouts. | Confirm with Ralph (#6/#9) & JC (#1) |
| **R4** | Use `ON DELETE RESTRICT` across operational foreign keys | Prevents accidentally deleting a category, product, branch, or option choice that is referenced by historical receipts or stock rows. | Confirm with Menard (#2) & Rei (#4) |
| **R5** | **Defer secondary composite benchmark indexes to Gate 3** | Migration `0001` intentionally includes only primary keys and `UNIQUE` constraints so JC (#1) can measure genuine unindexed baseline plans (`EXPLAIN (ANALYZE, BUFFERS)`) before applying approved index migrations. | Coordinate with JC (#1) |
| **R6** | Every Tier 1 table has an explicit `PRIMARY KEY` (no sequences needed for core pickup) | Satisfies PostgreSQL 18 logical replication requirements (updates/deletes require a PK or `REPLICA IDENTITY`) and avoids sequence drift across Replicas A & B in Gate 4. | Coordinate with Rei (#4) & Diane (#5) |

---

## 2. Mermaid ERD — Tier 1: Core Pickup Schema (Gate 1–2 Proposal)

```mermaid
erDiagram
    categories ||--o{ products : "classifies"
    products ||--o{ product_option_groups : "allows"
    option_groups ||--o{ product_option_groups : "assigned_to"
    option_groups ||--|{ option_choices : "defines"

    branches ||--o{ branch_stock : "holds"
    products ||--o{ branch_stock : "stocked_at"

    branches ||--o{ pickup_orders : "fulfills"
    pickup_orders ||--|{ order_items : "contains"
    products ||--o{ order_items : "ordered_as"
    order_items ||--o{ order_item_options : "customized_with"
    option_choices ||--o{ order_item_options : "selected_from"

    categories {
        smallint id PK "0..4 matching catalog.json"
        text name UK "NOT NULL"
        smallint position UK "NOT NULL, >= 0"
    }

    products {
        text slug PK "Stable URL/catalog ID"
        smallint category FK "NOT NULL -> categories.id"
        smallint position UK "NOT NULL, >= 0"
        text name "NOT NULL"
        integer price_cents "NOT NULL, > 0 (centavos)"
        jsonb presentation "NOT NULL (UI visual metadata only)"
    }

    option_groups {
        text code PK "e.g. temperature, size, milk, toppings"
        text label "NOT NULL"
        boolean multiple "NOT NULL, DEFAULT false"
    }

    option_choices {
        text group_code PK,FK "-> option_groups.code"
        smallint choice_number PK ">= 0, 0-based order"
        text label "NOT NULL"
        integer surcharge_cents "NOT NULL, >= 0"
    }

    product_option_groups {
        text product_slug PK,FK "-> products.slug"
        text group_code PK,FK "-> option_groups.code"
        smallint position "NOT NULL, >= 0"
    }

    branches {
        text code PK "e.g. sta-mesa, valenzuela, quezon-city"
        text name "NOT NULL"
        smallint position UK "NOT NULL, >= 0"
    }

    branch_stock {
        text branch_code PK,FK "-> branches.code"
        text product_slug PK,FK "-> products.slug"
        integer quantity "NOT NULL, >= 0"
    }

    pickup_orders {
        uuid order_id PK "Client-supplied idempotency UUID"
        text request_hash "NOT NULL, length = 64 (SHA-256 hex)"
        text branch_code FK "NOT NULL -> branches.code"
        timestamptz pickup_at "NOT NULL, >= created_at"
        bigint total_cents "NOT NULL, >= 0"
        boolean is_synthetic "NOT NULL, DEFAULT false"
        timestamptz created_at "NOT NULL, DEFAULT now()"
    }

    order_items {
        uuid order_id PK,FK "-> pickup_orders.order_id"
        smallint line_number PK ">= 0"
        text product_slug FK "NOT NULL -> products.slug"
        text product_name "NOT NULL (purchase snapshot)"
        smallint quantity "NOT NULL, 1..12"
        integer unit_price_cents "NOT NULL, > 0 (base + surcharges snapshot)"
    }

    order_item_options {
        uuid order_id PK,FK "-> order_items(order_id, line_number)"
        smallint line_number PK,FK "-> order_items(order_id, line_number)"
        text group_code PK,FK "-> option_choices(group_code, choice_number)"
        smallint choice_number PK,FK "-> option_choices(group_code, choice_number)"
        text choice_label "NOT NULL (purchase snapshot)"
        integer surcharge_cents "NOT NULL, >= 0 (purchase snapshot)"
    }
```

---

## 3. Mermaid ERD — Tier 2: Proposed Extensions (Post-Gate 2, Deferred to Migrations `0002+`)

> **Important:** None of the tables below are created in Migration `0001`. They are documented here so the team can approve how accounts, simulated payments, inventory movement history, loyalty, and favorites connect cleanly to Tier 1 without breaking guest pickup checkout.

```mermaid
erDiagram
    customers ||--o{ pickup_orders : "optional_owner"
    customers ||--o{ customer_favorites : "saves"
    products ||--o{ customer_favorites : "favorited_by"

    pickup_orders ||--o{ payments : "settled_by"
    branches ||--o{ inventory_movements : "tracks"
    products ||--o{ inventory_movements : "moves"
    pickup_orders ||--o{ inventory_movements : "triggered_by"

    customers ||--o{ loyalty_ledger : "earns_or_redeems"
    pickup_orders ||--o{ loyalty_ledger : "linked_to"

    customers {
        uuid customer_id PK "Proposed Tier 2"
        text email UK "NOT NULL (demo accounts only)"
        text password_hash "NOT NULL (Argon2/bcrypt hash)"
        text display_name "NOT NULL"
        boolean is_synthetic "NOT NULL, DEFAULT false"
        timestamptz created_at "NOT NULL, DEFAULT now()"
    }

    customer_favorites {
        uuid customer_id PK,FK "-> customers.customer_id"
        text product_slug PK,FK "-> products.slug"
        timestamptz created_at "NOT NULL, DEFAULT now()"
    }

    branches {
        text code PK "Existing Tier 1 table"
    }

    products {
        text slug PK "Existing Tier 1 table"
    }

    pickup_orders {
        uuid order_id PK "Existing Tier 1 table"
        uuid customer_id FK "NULLABLE -> customers.customer_id (guest = NULL)"
    }

    payments {
        uuid payment_id PK "Proposed Tier 2 (simulated only)"
        uuid order_id FK "NOT NULL -> pickup_orders.order_id"
        text method "NOT NULL (pay_at_pickup, demo_card, demo_ewallet)"
        text status "NOT NULL (pending, paid, voided, refunded)"
        bigint amount_cents "NOT NULL, >= 0"
        boolean is_synthetic "NOT NULL, DEFAULT false"
        timestamptz recorded_at "NOT NULL, DEFAULT now()"
    }

    inventory_movements {
        bigint movement_id PK "GENERATED ALWAYS AS IDENTITY (note Gate 4 seq rule)"
        text branch_code FK "NOT NULL -> branches.code"
        text product_slug FK "NOT NULL -> products.slug"
        uuid order_id FK "NULLABLE -> pickup_orders.order_id"
        integer delta_qty "NOT NULL, <> 0"
        text reason "NOT NULL (seed_initial, order_checkout, restock, adjustment)"
        boolean is_synthetic "NOT NULL, DEFAULT false"
        timestamptz created_at "NOT NULL, DEFAULT now()"
    }

    loyalty_ledger {
        bigint ledger_id PK "GENERATED ALWAYS AS IDENTITY (note Gate 4 seq rule)"
        uuid customer_id FK "NOT NULL -> customers.customer_id"
        uuid order_id FK "NULLABLE -> pickup_orders.order_id"
        integer points_delta "NOT NULL, <> 0"
        text reason "NOT NULL (order_earn, reward_redeem, adjustment)"
        boolean is_synthetic "NOT NULL, DEFAULT false"
        timestamptz created_at "NOT NULL, DEFAULT now()"
    }
```

> **Optional Post-Gate 2 Entities Noted in `WEBSITE_DESIGN_BRIEF.md`:** Ingredient-level **recipes** (bill-of-materials for drinks/pastries) and **promotions** (promo codes / discount rules) are intentionally deferred as optional Tier 2+ extensions — they can be added via separate reviewed Alembic migrations only if the team approves them for storefront/checkout scope.

---

## 4. Tier 1 Table & Column Data Dictionary (Migration `0001`)

### 4.1 `categories` *(Catalog Domain — Proposed 3NF Lookup)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `id` | `smallint` | `PRIMARY KEY`, `CHECK (id >= 0)` | Matches 0-based category IDs in `catalog.json` (`0..4`). |
| `name` | `text` | `NOT NULL`, `UNIQUE` | Display label (`Coffee`, `Matcha Series`, `Non-Coffee`, `Frappés`, `Bakehouse`). |
| `position` | `smallint` | `NOT NULL`, `UNIQUE`, `CHECK (position >= 0)` | Deterministic display sort order. |

### 4.2 `products` *(Catalog Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `slug` | `text` | `PRIMARY KEY` | Stable product identifier (e.g., `spanish`, `croissant`, `tiramisu`). |
| `category` | `smallint` | `NOT NULL`, `FK -> categories(id) ON DELETE RESTRICT`, `CHECK (category >= 0)` | Column name kept as `category` for compatibility with PR #8 queries. |
| `position` | `smallint` | `NOT NULL`, `UNIQUE`, `CHECK (position >= 0)` | Menu shelf display order (`0..28` initially, expandable to `0..119`). |
| `name` | `text` | `NOT NULL` | Current menu display name. |
| `price_cents` | `integer` | `NOT NULL`, `CHECK (price_cents > 0)` | Base price in exact integer centavos (`₱95` = `9500`). Avoids float rounding bugs. |
| `presentation` | `jsonb` | `NOT NULL` | Storefront visual/cutout metadata (images, descriptions, 3D/card presentation). Not queried for pricing or joins. |

### 4.3 `option_groups` *(Catalog Customization Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `code` | `text` | `PRIMARY KEY` | Group key (`temperature`, `size`, `milk`, `shots`, `ice`, `sweetness`, `toppings`, `serving`). |
| `label` | `text` | `NOT NULL` | UI group title (e.g., `Cup size`, `Milk choice`). |
| `multiple` | `boolean` | `NOT NULL`, `DEFAULT false` | `false` = single choice required; `true` = 0..N choices allowed (e.g., `toppings`). |

### 4.4 `option_choices` *(Catalog Customization Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `group_code` | `text` | `PRIMARY KEY (part 1)`, `FK -> option_groups(code) ON DELETE RESTRICT` | Parent customization group. |
| `choice_number` | `smallint` | `PRIMARY KEY (part 2)`, `CHECK (choice_number >= 0)` | 0-based index within the group (matches storefront selection payload). |
| `label` | `text` | `NOT NULL` | Current choice label (e.g., `Oat milk`, `Upsize 16 oz`, `Warmed`). |
| `surcharge_cents` | `integer` | `NOT NULL`, `CHECK (surcharge_cents >= 0)` | Additional charge in centavos (`0` for free options; `2500` for `+₱25`). |

### 4.5 `product_option_groups` *(Catalog Customization Junction)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `product_slug` | `text` | `PRIMARY KEY (part 1)`, `FK -> products(slug) ON DELETE RESTRICT` | Product permitting this option group. |
| `group_code` | `text` | `PRIMARY KEY (part 2)`, `FK -> option_groups(code) ON DELETE RESTRICT` | Allowed option group for the product. |
| `position` | `smallint` | `NOT NULL`, `CHECK (position >= 0)` | Display order of option groups in the product studio. |

> Note: Pastries with no customization (e.g., `tiramisu`, `basque-cheesecake`, `vanilla-puff`) simply have zero rows in `product_option_groups`.

### 4.6 `branches` *(Branch Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `code` | `text` | `PRIMARY KEY` | Stable branch slug (`sta-mesa`, `valenzuela`, `quezon-city`). |
| `name` | `text` | `NOT NULL` | Human-readable branch name (`Sta. Mesa`, `Valenzuela`, `Quezon City`). |
| `position` | `smallint` | `NOT NULL`, `UNIQUE`, `CHECK (position >= 0)` | Branch picker sort order. |

### 4.7 `branch_stock` *(Inventory Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `branch_code` | `text` | `PRIMARY KEY (part 1)`, `FK -> branches(code) ON DELETE RESTRICT` | Branch holding the stock. |
| `product_slug` | `text` | `PRIMARY KEY (part 2)`, `FK -> products(slug) ON DELETE RESTRICT` | Product stocked at the branch. |
| `quantity` | `integer` | `NOT NULL`, `CHECK (quantity >= 0)` | Available units; locked with `SELECT ... FOR UPDATE` in `ORDER BY product_slug` order during checkout to prevent overselling and deadlocks. |

### 4.8 `pickup_orders` *(Order & Receipt Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `order_id` | `uuid` | `PRIMARY KEY` | Client-supplied idempotency key; prevents duplicate charges/stock deductions on retries. |
| `request_hash` | `text` | `NOT NULL`, `CHECK (length(request_hash) = 64)` | Canonical SHA-256 hex digest of the order payload (detects conflicting payload reuse with HTTP `409`). |
| `branch_code` | `text` | `NOT NULL`, `FK -> branches(code) ON DELETE RESTRICT` | Pickup branch. |
| `pickup_at` | `timestamptz` | `NOT NULL`, `CHECK (pickup_at >= created_at)` | Scheduled pickup timestamp (`asap`, `+30m`, `+60m`). |
| `total_cents` | `bigint` | `NOT NULL`, `CHECK (total_cents >= 0)` | Final order total in centavos (`bigint` prevents 32-bit overflow on large/aggregated sums). |
| `is_synthetic` | `boolean` | `NOT NULL`, `DEFAULT false` | Provenance flag (`true` for seeded fixtures & Gate 3 synthetic loads; `false` for interactive checkout). |
| `created_at` | `timestamptz` | `NOT NULL`, `DEFAULT now()` | Order creation timestamp in UTC-aware `timestamptz`. |

### 4.9 `order_items` *(Order Line Items Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `order_id` | `uuid` | `PRIMARY KEY (part 1)`, `FK -> pickup_orders(order_id) ON DELETE RESTRICT` | Parent order. |
| `line_number` | `smallint` | `PRIMARY KEY (part 2)`, `CHECK (line_number >= 0)` | 0-based item index within the order. |
| `product_slug` | `text` | `NOT NULL`, `FK -> products(slug) ON DELETE RESTRICT` | Catalog reference for analytics & FK integrity. |
| `product_name` | `text` | `NOT NULL` | **Intentional snapshot:** name at purchase time. |
| `quantity` | `smallint` | `NOT NULL`, `CHECK (quantity BETWEEN 1 AND 12)` | Units on this line (matches checkout Pydantic guardrail `1..12`). |
| `unit_price_cents` | `integer` | `NOT NULL`, `CHECK (unit_price_cents > 0)` | **Intentional snapshot:** base price + selected option surcharges at purchase time. |

### 4.10 `order_item_options` *(Selected Customizations Domain)*
| Column | PostgreSQL Type | Constraints | Notes |
|---|---|---|---|
| `order_id` | `uuid` | `PRIMARY KEY (part 1)`, composite FK -> `order_items(order_id, line_number) ON DELETE RESTRICT` | Parent order. |
| `line_number` | `smallint` | `PRIMARY KEY (part 2)`, composite FK -> `order_items(order_id, line_number) ON DELETE RESTRICT` | Parent line item. |
| `group_code` | `text` | `PRIMARY KEY (part 3)`, composite FK -> `option_choices(group_code, choice_number) ON DELETE RESTRICT` | Selected option group. |
| `choice_number` | `smallint` | `PRIMARY KEY (part 4)`, composite FK -> `option_choices(group_code, choice_number) ON DELETE RESTRICT` | Selected choice index within the group. |
| `choice_label` | `text` | `NOT NULL` | **Intentional snapshot:** choice text at purchase time. |
| `surcharge_cents` | `integer` | `NOT NULL`, `CHECK (surcharge_cents >= 0)` | **Intentional snapshot:** choice surcharge at purchase time. |

---

## 5. Normalization Analysis (1NF, 2NF, 3NF) & Intentional Denormalization

### First Normal Form (1NF)
- Every table has an explicit primary key and atomic relational columns.
- Repeating groups are eliminated: an order does not store comma-separated product lists (`order_items`), and a line item does not store concatenated option strings (`order_item_options`).
- **Scope note on `products.presentation` (`JSONB`):** `presentation` stores strictly non-relational UI asset/visual metadata (e.g., cutout asset paths, display subtitles, beverage layer hints) that is returned wholesale to the storefront and **never** participates in relational joins, foreign keys, inventory checks, or price calculations. All relational attributes (`slug`, `category`, `position`, `name`, `price_cents`, option mappings) are first-class typed columns.

### Second Normal Form (2NF)
- All single-column PK tables (`categories`, `products`, `option_groups`, `branches`, `pickup_orders`) automatically satisfy 2NF.
- In every composite-PK table, every non-key attribute depends on the **entire** composite primary key, not a subset:
  - `option_choices(group_code, choice_number)` → `label` and `surcharge_cents` depend on both the group and choice number.
  - `product_option_groups(product_slug, group_code)` → `position` is the display position of *that specific group* on *that specific product*.
  - `branch_stock(branch_code, product_slug)` → `quantity` depends on both the branch and the product.
  - `order_items(order_id, line_number)` → `product_slug`, `product_name`, `quantity`, `unit_price_cents` depend on the specific line of that specific order.
  - `order_item_options(order_id, line_number, group_code, choice_number)` → `choice_label` and `surcharge_cents` depend on the full 4-column key.

### Third Normal Form (3NF)
- Operational lookup tables eliminate transitive dependencies:
  - `categories(id, name, position)` removes category names from `products` (`products.category -> categories.id`).
  - `branches(code, name, position)` removes branch names from `pickup_orders` and `branch_stock`.
  - `option_groups(code, label, multiple)` removes group metadata from `option_choices` and `product_option_groups`.
- No non-key column in catalog or inventory tables determines another non-key column.

### Intentional, Documented Denormalization (3 Justified Exceptions)
In real transactional OLTP systems, strict 3NF is intentionally relaxed in three bounded places for **audit correctness** and **concurrency performance**:

1. **Historical Receipt Snapshots (`order_items.product_name`, `order_items.unit_price_cents`, `order_item_options.choice_label`, `order_item_options.surcharge_cents`):**
   - *Why:* Menu prices and product/option labels change over time. If historical orders computed totals via live joins to `products.price_cents` and `option_choices.surcharge_cents`, editing a drink's price later would silently corrupt every historical receipt.
   - *Safeguard:* Foreign keys (`product_slug`, `(group_code, choice_number)`) are still enforced for referential integrity and analytics while snapshot columns preserve immutable financial history.
2. **Materialized Order Total (`pickup_orders.total_cents`):**
   - *Why:* Avoids re-aggregating `order_items` for receipt lookups, order-history lists, and future payment reconciliation.
   - *Safeguard:* Computed inside the same ACID checkout transaction and verified continuously by `schema/scripts/verify_integrity.sql` (`orders.total_cents = SUM(quantity * unit_price_cents)`).
3. **Current Stock Counter (`branch_stock.quantity`):**
   - *Why:* Allows fast row-level concurrency control (`SELECT ... FOR UPDATE ORDER BY product_slug`) during simultaneous checkouts without scanning a growing `inventory_movements` ledger on every purchase.
   - *Safeguard:* Protected by `CHECK (quantity >= 0)` and row locks inside the checkout transaction; when Tier 2 `inventory_movements` is added later, stock mutations update both in one transaction.

---

## 6. Referential Integrity, Business Rules & Gate 4 Logical Replication Readiness

### Database-Enforced Constraints vs. Transaction/Audit Rules
| Rule | Enforcement Layer | Why Here? |
|---|---|---|
| Valid category, product, branch, option choice references | PostgreSQL `FOREIGN KEY ... ON DELETE RESTRICT` | Cannot be bypassed by any client or bulk loader; protects historical integrity. |
| Positive prices (`> 0`), non-negative surcharges/stock/totals (`>= 0`), line qty `1..12`, 64-char SHA-256 hash, `pickup_at >= created_at` | PostgreSQL `CHECK` constraints | Fast single-row invariants enforced unconditionally at commit time. |
| No overselling under concurrent requests + deadlock prevention | Checkout transaction (`SELECT ... FROM branch_stock ... ORDER BY product_slug FOR UPDATE`) | Sorting locked rows by `product_slug` enforces a deterministic lock acquisition order across concurrent transactions. |
| Idempotent order retries (`order_id` + `request_hash`) | Primary key `ON CONFLICT (order_id) DO NOTHING` + `request_hash` comparison | Guarantees duplicate submissions return the exact receipt without deducting stock twice. |
| Product-option compatibility, single-select cardinality (`multiple = false`), and hot drinks having no `ice` option | Checkout validation (`checkout.py`) + read-only SQL audit (`schema/scripts/verify_integrity.sql`) | Cross-table/multi-row business rules cleanly validated in app logic and verified by SQL audits (zero violations). |

### Gate 4 Logical Replication Readiness (Coordinated with Rei #4 & Diane #5)
1. **Primary keys everywhere:** PostgreSQL 18 logical replication requires a `PRIMARY KEY` (or explicit `REPLICA IDENTITY`) to replicate `UPDATE` and `DELETE` operations. Every single Tier 1 table has an explicit PK.
2. **No sequence drift in Tier 1:** Because `pickup_orders` uses client-supplied UUIDs and catalog/branch tables use explicit slugs/IDs, Tier 1 has **zero PostgreSQL sequences** that could fall out of sync between Primary (Michell) and Replicas A/B (Diane/Rei).
3. **Tier 2 sequence awareness:** When Tier 2 tables using `GENERATED ALWAYS AS IDENTITY` (`inventory_movements`, `loyalty_ledger`) are introduced in later migrations, logical replication will **not** automatically synchronize sequence values—Rei's Gate 5 recovery runbook (`infra/backup/REPLICA_B_PLAN.md`) documents resynchronizing sequences before any emergency manual promotion.

# Module 02 — Option B Schema, Data Types, Keys, Constraints & SQL

**Why it matters:** This is the heart of our project. Every teammate must be able to draw our **Option B** tables on a whiteboard, explain every key and constraint, and explain *why* we chose Option B over a heavily normalized 10-table schema.

---

## 1. Option B ERD (6 Core Tables + 1 Optional Session Table)

```mermaid
erDiagram
    users ||--o{ pickup_orders : "user_id (nullable for guests)"
    users ||--o{ user_sessions : "user_id"
    branches ||--o{ branch_stock : "branch_code"
    products ||--o{ branch_stock : "product_slug"
    branches ||--o{ pickup_orders : "branch_code"
    pickup_orders ||--|{ order_items : "order_id"
    products ||--o{ order_items : "product_slug"
```

### What each table stores for our ₱315 pickup order
1. **`users`** — Registered accounts (`email`, `password_hash`, `full_name`). Guest orders do not need a row here.
2. **`branches`** — The 3 pickup stores (`sta-mesa`, `valenzuela`, `quezon-city`).
3. **`products`** — Menu catalog (`cafe-latte`, `price_cents = 15000`, `options_json` listing allowed choices & surcharges).
4. **`branch_stock`** — Live unit count per store + product (`(valenzuela, cafe-latte) -> 30`, drops to `29`).
5. **`pickup_orders`** — One row per receipt (`valenzuela`, `total_cents = 31500`, `pickup_at`, nullable `user_id`, `is_synthetic`).
6. **`order_items`** — One row per line on the receipt (Line 1: `cafe-latte` + `selected_options` JSONB; Line 2: `ham-cheese-croissant` + `selected_options` JSONB).
7. **`user_sessions`** *(optional, if using DB-backed login sessions)* — Active login tokens linked to `users`.

---

## 2. The Small Details That Professors & Job Interviewers Love Asking

| Detail | What Option B uses | Why it matters (the real reason) |
|---|---|---|
| **Money type** | `INTEGER` / `BIGINT` centavos (`31500` = ₱315.00) | **Never use `FLOAT`/`REAL` for money!** Floating-point math has rounding errors (`0.1 + 0.2 = 0.30000000000000004`). Integer centavos are exact and fast. |
| **Order & User IDs** | `UUID` (client/server generated) instead of `SERIAL` | `SERIAL` uses sequences, and **PostgreSQL logical replication does NOT automatically replicate sequence state**. UUIDs avoid sequence collisions and let checkout safely detect duplicate retries. |
| **Composite Primary Key** | `PRIMARY KEY (branch_code, product_slug)` on `branch_stock` | Guarantees a branch can never have two separate stock rows for the same product. Similarly, `(order_id, line_number)` uniquely identifies every line on a receipt. |
| **Timestamps** | `TIMESTAMPTZ` (timestamp with time zone) | Stores an exact point in UTC and converts cleanly for display. Plain `TIMESTAMP` loses timezone context and breaks when laptops have different clock settings. |
| **Delete behavior** | `ON DELETE RESTRICT` on foreign keys | Prevents accidentally deleting a product or branch that already appears in historical receipts. (`ON DELETE CASCADE` would silently wipe out financial order history!) |
| **Intentional denormalization** | `product_name` and `unit_price_cents` copied onto `order_items` | If Café Latte changes from ₱150 to ₱170 next month, last month's receipt must still show **₱150**. Copying purchase-time values preserves historical accuracy. |
| **Normalization tradeoff** | Options stored in `JSONB` (`products.options_json`, `order_items.selected_options`) | Matches the professor's guidance to avoid unnecessary normalization (2NF–5NF). Cuts 4 extra option tables (`option_groups`, `option_choices`, `product_option_groups`, `order_item_options`), speeds up `COPY` bulk loads, and simplifies replication. **Tradeoff:** FastAPI must validate allowed option choices in Python because PostgreSQL no longer has FKs on each option choice. |
| **Check constraints** | `CHECK (quantity >= 0)`, `CHECK (price_cents > 0)`, `CHECK (total_cents >= 0)` | Even if a bug slips past FastAPI, PostgreSQL refuses negative stock or negative prices at the database layer. |
| **Synthetic provenance** | `is_synthetic BOOLEAN NOT NULL DEFAULT false` | Clearly distinguishes generated benchmark orders from manual demo orders (`AGENTS.md` Rule 8). |

---

## 3. Hands-On Lab: Build Option B in `coffee_learn` & Test Constraints

Connect to your practice database (`psql -h 127.0.0.1 -p 5432 -U postgres -d coffee_learn` on Windows, or `psql -h localhost -p 5432 -d coffee_learn` on macOS) and run these step by step.

### Step A — Create the Option B tables
```sql
CREATE TABLE users (
    user_id       uuid PRIMARY KEY,
    email         text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    full_name     text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE branches (
    branch_code text PRIMARY KEY,
    name        text NOT NULL,
    position    smallint NOT NULL UNIQUE
);

CREATE TABLE products (
    product_slug text PRIMARY KEY,
    category     text NOT NULL,
    name         text NOT NULL,
    price_cents  integer NOT NULL CHECK (price_cents > 0),
    options_json jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE branch_stock (
    branch_code  text NOT NULL REFERENCES branches(branch_code) ON DELETE RESTRICT,
    product_slug text NOT NULL REFERENCES products(product_slug) ON DELETE RESTRICT,
    quantity     integer NOT NULL CHECK (quantity >= 0),
    PRIMARY KEY (branch_code, product_slug)
);

CREATE TABLE pickup_orders (
    order_id     uuid PRIMARY KEY,
    request_hash text NOT NULL CHECK (length(request_hash) = 64),
    user_id      uuid REFERENCES users(user_id) ON DELETE RESTRICT, -- NULL = guest checkout
    branch_code  text NOT NULL REFERENCES branches(branch_code) ON DELETE RESTRICT,
    pickup_at    timestamptz NOT NULL,
    total_cents  bigint NOT NULL CHECK (total_cents >= 0),
    is_synthetic boolean NOT NULL DEFAULT false,
    created_at   timestamptz NOT NULL DEFAULT now(),
    CHECK (pickup_at >= created_at)
);

CREATE TABLE order_items (
    order_id         uuid NOT NULL REFERENCES pickup_orders(order_id) ON DELETE RESTRICT,
    line_number      smallint NOT NULL CHECK (line_number >= 1),
    product_slug     text NOT NULL REFERENCES products(product_slug) ON DELETE RESTRICT,
    product_name     text NOT NULL,
    quantity         smallint NOT NULL CHECK (quantity BETWEEN 1 AND 12),
    unit_price_cents integer NOT NULL CHECK (unit_price_cents > 0),
    selected_options jsonb NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (order_id, line_number)
);
```

Inspect one table with `\d pickup_orders` so you can see how PostgreSQL stores its PK, FKs, and CHECK constraints.

### Step B — Insert our ₱315 pickup order
```sql
INSERT INTO branches VALUES ('valenzuela', 'Valenzuela', 1);

INSERT INTO products VALUES
  ('cafe-latte', 'coffee', 'Café Latte', 13500,
   '{"temp": [["Iced", 0], ["Hot", 0]], "size": [["12 oz", 0], ["16 oz", 1500]]}'::jsonb),
  ('ham-cheese-croissant', 'bakehouse', 'Ham & Cheese Croissant', 16500,
   '{"serving": [["As is", 0], ["Warmed", 0]]}'::jsonb);

INSERT INTO branch_stock VALUES
  ('valenzuela', 'cafe-latte', 30),
  ('valenzuela', 'ham-cheese-croissant', 30);

-- Save a guest order (user_id is NULL) for ₱315 (31500 centavos)
INSERT INTO pickup_orders (order_id, request_hash, user_id, branch_code, pickup_at, total_cents)
VALUES (
  '00000000-0000-4000-8000-000000000315',
  repeat('a', 64),
  NULL,
  'valenzuela',
  now() + interval '30 minutes',
  31500
);

INSERT INTO order_items VALUES
  ('00000000-0000-4000-8000-000000000315', 1, 'cafe-latte', 'Café Latte', 1, 15000,
   '{"temp": "Hot", "size": "16 oz"}'::jsonb),
  ('00000000-0000-4000-8000-000000000315', 2, 'ham-cheese-croissant', 'Ham & Cheese Croissant', 1, 16500,
   '{"serving": "Warmed"}'::jsonb);
```

### Step C — Query the receipt using `JOIN` and `JSONB` operators
```sql
-- Read the full receipt: JOIN 3 tables and extract JSONB text with ->>
SELECT
    o.order_id,
    b.name AS branch,
    o.total_cents / 100.0 AS total_php,
    i.line_number,
    i.product_name,
    i.quantity,
    i.selected_options ->> 'temp'    AS drink_temp,
    i.selected_options ->> 'size'    AS drink_size,
    i.selected_options ->> 'serving' AS pastry_serving
FROM pickup_orders o
JOIN branches b    ON b.branch_code = o.branch_code
JOIN order_items i ON i.order_id = o.order_id
WHERE o.order_id = '00000000-0000-4000-8000-000000000315'
ORDER BY i.line_number;
```
> **Small JSONB detail:** `->` returns JSON (with quotes, e.g., `"Hot"`), while `->>` returns plain `TEXT` (no quotes, e.g., `Hot`).

### Step D — Watch PostgreSQL block bad data (3 intentional errors!)
Run each statement below and read the exact error message:
```sql
-- 1. Foreign Key violation (fake branch 'mars')
INSERT INTO pickup_orders (order_id, request_hash, branch_code, pickup_at, total_cents)
VALUES ('00000000-0000-4000-8000-000000000999', repeat('b', 64), 'mars', now() + interval '10 minutes', 1000);

-- 2. CHECK constraint violation (negative stock)
UPDATE branch_stock SET quantity = -1 WHERE branch_code = 'valenzuela' AND product_slug = 'cafe-latte';

-- 3. ON DELETE RESTRICT violation (trying to delete a product already on a receipt)
DELETE FROM products WHERE product_slug = 'cafe-latte';
```

---

## 4. Expected Output & Self-Verification

- Step C returns **2 rows** showing `Valenzuela`, `315.00`, Line 1 (`Café Latte`, `Hot`, `16 oz`), Line 2 (`Ham & Cheese Croissant`, `Warmed`).
- Step D fails **all 3 times** with:
  1. `violates foreign key constraint`
  2. `violates check constraint "branch_stock_quantity_check"`
  3. `update or delete on table "products" violates foreign key constraint`

---

## 5. Professor Defense Q&A

1. **Q: Why did you choose Option B (6–7 tables with JSONB) instead of normalizing every option into 10+ tables?**
   **A:** Our professor advised avoiding unnecessary higher normalization. Core transactional entities (`users`, `branches`, `products`, `branch_stock`, `pickup_orders`, `order_items`) stay cleanly normalized with strict PK/FKs, while flexible drink/pastry options live in `JSONB`. This reduces joins, speeds up bulk loading, and simplifies logical replication; the tradeoff is validating allowed options in FastAPI.
2. **Q: Why store `product_name` and `unit_price_cents` inside `order_items` if they already exist in `products`?**
   **A:** That is intentional denormalization for audit/receipt accuracy. Menu prices and names change over time, so copying the price at purchase time guarantees old receipts always match what the customer actually paid.
3. **Q: Why integer centavos (`price_cents`) instead of `FLOAT`?**
   **A:** Binary floating-point numbers cannot represent base-10 decimals like `0.10` exactly and accumulate rounding errors in sums. Integer centavos guarantee exact arithmetic.
4. **Q: Why allow `user_id` to be `NULL` on `pickup_orders`?**
   **A:** So both logged-in customers (who get `user_id` linked to `users` for order history) and guest checkouts (`user_id IS NULL`) use the exact same order and stock-deduction pipeline.
5. **Q: Why `UUID` instead of `SERIAL` for `order_id`?**
   **A:** Logical replication does not sync `SERIAL` sequences, and client-generated UUIDs allow idempotent checkout retries (covered in Module 03).

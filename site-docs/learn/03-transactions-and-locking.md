# Module 03 — Transactions, Row Locks, Deadlocks & Idempotent Retries

**Why it matters:** Checkout is where real money and inventory break under concurrent users. Understanding transactions and row locks is one of the top skills tested in both DBMS defenses and backend job interviews.

---

## 1. Plain-English Concepts & Small Details That Matter

- **Transaction (`BEGIN` ... `COMMIT` / `ROLLBACK`):**
  - A transaction wraps multiple SQL statements into **one indivisible unit**.
  - For our ₱315 checkout, PostgreSQL must do **three things together**:
    1. Insert the row in `pickup_orders`
    2. Insert the 2 rows in `order_items`
    3. Subtract `1` from `branch_stock` for `cafe-latte` and `ham-cheese-croissant` at `valenzuela`
  - If step 3 fails (out of stock!), **`ROLLBACK`** automatically erases steps 1 and 2 so you never save a paid-looking receipt for an out-of-stock item.
- **ACID in 4 short lines:**
  - **Atomicity:** All-or-nothing (`COMMIT` saves everything; `ROLLBACK` undoes everything).
  - **Consistency:** Every PK, FK, and `CHECK (quantity >= 0)` rule holds before and after the transaction.
  - **Isolation:** Two customers checking out at the exact same millisecond don't corrupt each other's stock math.
  - **Durability:** Once `COMMIT` succeeds, PostgreSQL writes it to its **WAL (Write-Ahead Log)** on disk so even a sudden power cut won't lose the order.
- **The Race Condition (Overselling Bug) & `SELECT ... FOR UPDATE`:**
  - Suppose Valenzuela has **`1` croissant left**, and Ana and Ben click "Place Order" at the same millisecond.
  - **Without a row lock:** Both read `quantity = 1`, both think "great, 1 is enough!", and both try to sell the last croissant.
  - **With `SELECT quantity FROM branch_stock WHERE ... FOR UPDATE`:** PostgreSQL locks that exact stock row for Ana until she `COMMIT`s or `ROLLBACK`s. Ben's query pauses for a few milliseconds, then sees `quantity = 0` and cleanly gets HTTP `409 Conflict` ("insufficient stock").
- **Small detail that prevents deadlocks (lock ordering!):**
  - Suppose Ana's cart has `[cafe-latte, croissant]` and Ben's cart has `[croissant, cafe-latte]`.
  - If Ana locks `cafe-latte` first and waits for `croissant`, while Ben locks `croissant` first and waits for `cafe-latte`, **both freeze forever** — that is a **deadlock**.
  - **Fix:** Always lock rows in a **consistent sorted order** (`ORDER BY product_slug` in `SELECT ... FOR UPDATE`). Both Ana and Ben lock `cafe-latte` first, then `croissant` — deadlock becomes impossible!
- **Idempotency (`order_id` UUID + `request_hash`):**
  - What if Wi-Fi blinks right after clicking "Place Order" and the browser retries the exact same request?
  - The browser generates one `order_id` (UUID) per checkout click. FastAPI computes a SHA-256 `request_hash` of the cart contents and runs `INSERT INTO pickup_orders ... ON CONFLICT (order_id) DO NOTHING`.
  - **Same `order_id` + same `request_hash`:** Return the already-saved receipt without subtracting stock a second time!
  - **Same `order_id` + different `request_hash`:** Return HTTP `409 Conflict` (someone tried to reuse an order ID for a different cart).
- **ASAP Clock-Skew Detail (Gate 4):**
  - When computing `pickup_at` for an `asap` order, let PostgreSQL evaluate both `created_at` and `pickup_at` using the **same database timestamp** (e.g., `now()`), rather than mixing Windows 1's Python clock with Windows 3's PostgreSQL clock—otherwise a 1-second clock difference can trip `CHECK (pickup_at >= created_at)`.

---

## 2. Hands-On Lab: Watch `ROLLBACK` and `FOR UPDATE` Live in `coffee_learn`

Connect to `coffee_learn` (from Module 02).

### Experiment 1 — Successful Checkout Transaction (`COMMIT`)
```sql
-- Check starting stock (should be 30 each)
SELECT product_slug, quantity FROM branch_stock WHERE branch_code = 'valenzuela' ORDER BY product_slug;

BEGIN;

-- Lock both stock rows in sorted order (prevents overselling AND deadlocks)
SELECT product_slug, quantity
FROM branch_stock
WHERE branch_code = 'valenzuela'
  AND product_slug IN ('cafe-latte', 'ham-cheese-croissant')
ORDER BY product_slug
FOR UPDATE;

-- Deduct 1 unit of each
UPDATE branch_stock
SET quantity = quantity - 1
WHERE branch_code = 'valenzuela'
  AND product_slug IN ('cafe-latte', 'ham-cheese-croissant');

COMMIT;

-- Verify stock dropped from 30 to 29
SELECT product_slug, quantity FROM branch_stock WHERE branch_code = 'valenzuela' ORDER BY product_slug;
```

### Experiment 2 — Failed Oversize Checkout (`ROLLBACK`)
Suppose someone tries to buy `50` croissants when only `29` remain:
```sql
BEGIN;

-- Provisional order inserted first
INSERT INTO pickup_orders (order_id, request_hash, branch_code, pickup_at, total_cents)
VALUES ('00000000-0000-4000-8000-000000000998', repeat('c', 64), 'valenzuela', now() + interval '30 minutes', 825000);

-- Try to deduct 50 units -> FAILS CHECK (quantity >= 0)!
UPDATE branch_stock
SET quantity = quantity - 50
WHERE branch_code = 'valenzuela' AND product_slug = 'ham-cheese-croissant';

-- PostgreSQL puts the transaction in an aborted state; roll it back cleanly
ROLLBACK;

-- Prove BOTH the provisional order disappeared AND stock stayed at 29!
SELECT count(*) AS failed_order_exists FROM pickup_orders WHERE order_id = '00000000-0000-4000-8000-000000000998';
SELECT product_slug, quantity FROM branch_stock WHERE branch_code = 'valenzuela' ORDER BY product_slug;
```

### Experiment 3 (Optional Pair Exercise) — Feel a Real Row Lock in Two Terminals
1. Open **two** `psql` windows connected to `coffee_learn`.
2. In **Terminal 1**, run `BEGIN;` and `SELECT * FROM branch_stock WHERE branch_code = 'valenzuela' AND product_slug = 'cafe-latte' FOR UPDATE;` (do **not** commit yet!).
3. In **Terminal 2**, run the exact same `SELECT ... FOR UPDATE;`. Notice Terminal 2 **waits**!
4. In **Terminal 1**, run `COMMIT;`. Terminal 2 immediately unblocks and gets the fresh row.

---

## 3. Expected Output & Self-Verification

- After Experiment 1: both `cafe-latte` and `ham-cheese-croissant` show `quantity = 29`.
- After Experiment 2: `failed_order_exists` = `0`, and both stock counts are still `29`.

---

## 4. Professor Defense Q&A

1. **Q: How does your system prevent two users from buying the last croissant at the exact same time?**
   **A:** Checkout runs inside a single PostgreSQL transaction and locks the target `branch_stock` rows with `SELECT ... FOR UPDATE`. The second user waits until the first transaction commits, then sees `quantity = 0` and receives HTTP `409 Conflict`.
2. **Q: What happens if checkout crashes after inserting `pickup_orders` but before updating `branch_stock`?**
   **A:** PostgreSQL rolls back the entire transaction (Atomicity), removing the provisional order so no ghost receipt or wrong stock count is left behind.
3. **Q: How do you prevent deadlocks when two customers order the same two items in opposite cart order?**
   **A:** We sort the product slugs (`ORDER BY product_slug`) before locking with `FOR UPDATE`, so every checkout acquires row locks in the exact same order.
4. **Q: What happens if a customer's Wi-Fi drops and their browser sends the same checkout request twice?**
   **A:** The request includes a client-generated `order_id` UUID and we store a SHA-256 `request_hash`. If the same UUID and identical payload arrive again, FastAPI returns the saved receipt without deducting stock twice (idempotency).

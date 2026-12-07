# Module 05 — Backups, Restore & Real PostgreSQL Performance Benchmarks

**Lead Owners:** Rei (Backup/Restore — Win 4), JC (SQL Benchmarks & Dashboard — Win 2), Ralph (Synthetic Data & Locust — Chromebook)
**Why it matters:** A database you cannot back up and restore is a ticking time bomb, and a performance claim without `EXPLAIN (ANALYZE, BUFFERS)` is just guessing. Both are core daily skills for real DB/backend engineers.

---

## 1. Part A — Backups & Restore (Rei's Core Domain)

### Small Details That Matter
- **`pg_dump -Fc` (Custom Binary Format) vs. `pg_dump -Fp` (Plain SQL):**
  - **`-Fc` (Custom):** Compressed, supports parallel/selective restore, restored with **`pg_restore`**. Best default for real databases.
  - **`-Fp` (Plain SQL):** Human-readable `.sql` text file, restored with **`psql -f`**. Easy to inspect in an editor for small databases.
- **Atomic restore flags:**
  - Always pass `--single-transaction --exit-on-error` to `pg_restore` (or `-v ON_ERROR_STOP=1` to `psql`). Without them, a mid-restore error leaves a half-broken database silently!
- **Never trust exit code `0` alone:** Always verify restored **table row counts**, **order sums** (`SUM(total_cents)`), and **0 orphan FK rows** against the source database.
- **Safety guardrails:**
  - Store `.dump`/`.sql` backup files **outside the Git repository** (e.g., `%TEMP%\pg_backup_practice` or `~/pg_backups`) so dumps are never accidentally committed to public GitHub.
  - Scripts that recreate practice databases must require an explicit `-Reset` flag (or confirmation) before running `DROP DATABASE`.

### Hands-On Backup & Restore Drill (Run on `coffee_learn`)
```bash
# 1. Dump coffee_learn in custom format (-Fc) OUTSIDE the git repo
pg_dump -h 127.0.0.1 -p 5432 -U postgres -Fc -f /tmp/coffee_learn.dump coffee_learn

# 2. Create a fresh target database and restore atomically
createdb -h 127.0.0.1 -p 5432 -U postgres coffee_learn_restored
pg_restore -h 127.0.0.1 -p 5432 -U postgres -d coffee_learn_restored --single-transaction --exit-on-error /tmp/coffee_learn.dump

# 3. Verify row count AND money total match!
psql -h 127.0.0.1 -p 5432 -U postgres -d coffee_learn_restored -c "SELECT count(*) AS orders, COALESCE(SUM(total_cents), 0) AS sum_cents FROM pickup_orders;"
```
*(On Windows PowerShell, use `$env:TEMP\coffee_learn.dump` instead of `/tmp/coffee_learn.dump`.)*

---

## 2. Part B — Real Performance Benchmarks (JC & Ralph's Core Domain)

### Why 120 Products Alone Won't Show a PostgreSQL Bottleneck
1. In the prototype, `GET /api/v1/catalog` fetches all products once and the **browser filters them in JavaScript** — PostgreSQL isn't even running a search query!
2. Even in SQL, 120 rows is a few kilobytes (fits in 1–2 PostgreSQL 8 KB memory pages) and finishes in `< 1 ms`.
3. **Real DBMS solution:** Keep ~120 menu products and scale **historical transaction tables** (`pickup_orders`, `order_items`) in measured stages (**10,000 → 100,000 → 1,000,000 rows**) using a **fixed random seed** (so every teammate and every before/after run uses identical data) and fast bulk `COPY` loading on Windows 3 (Michell). **Never use `sleep()` or fake numbers.**

### How to Read `EXPLAIN (ANALYZE, BUFFERS)` (Small Details!)
Run `EXPLAIN (ANALYZE, BUFFERS) SELECT ...;` — it **actually executes** the query and prints 5 critical numbers:
1. **Scan type:**
   - `Seq Scan` (Sequential Scan) = PostgreSQL reads *every single row* in the table from start to finish (slow on 1,000,000 orders!).
   - `Index Scan` / `Index Only Scan` = PostgreSQL jumps directly to matching rows via a **B-tree index** (milliseconds even on millions of rows).
2. **`actual time=first..last` & `Execution Time`:** Real wall-clock time in milliseconds (`ms`).
3. **`rows=` vs `Rows Removed by Filter:`** If `Rows Removed by Filter: 999980` appears, PostgreSQL read a million rows just to throw 99.998% away — classic sign of a missing index!
4. **`Buffers: shared hit=X read=Y`:**
   - `shared hit` = page was already cached in RAM (**warm cache**).
   - `shared read` = page had to be read from SSD/disk (**cold cache**, much slower).
   - **Small detail:** Always run each benchmark query **multiple times** (e.g., 1 cold run + 5 warm runs) on the **exact same dataset** before and after adding an index, and report both cache state and median/p95!
5. **Composite Index Column Order (Leftmost Prefix Rule):**
   - For Ana's order history: `WHERE user_id = $1 ORDER BY created_at DESC LIMIT 20`
   - Index **`(user_id, created_at DESC)`** lets PostgreSQL jump straight to Ana's rows *already sorted newest-first* and stop after reading 20 rows!
   - Reversing it to `(created_at DESC, user_id)` is much worse because Ana's orders are scattered across all dates.
   - **Tradeoff of indexes:** Indexes speed up `SELECT` reads, but every extra index adds disk space and slightly slows down `INSERT`/`UPDATE` writes (because PostgreSQL has to update the index too).

### Query Time vs. HTTP Latency vs. Throughput (Locust)
- **SQL Execution Time (JC — `EXPLAIN ANALYZE`):** Time spent inside PostgreSQL alone (e.g., `4.2 ms`).
- **HTTP Latency / p95 (Ralph — Locust):** End-to-end time from click to response (`Browser/Locust → Wi-Fi → FastAPI → PostgreSQL → FastAPI → Wi-Fi`). **p95 = 45 ms** means 95% of requests finished in 45 ms or faster (much more honest than average latency, which hides slow spikes!).
- **Throughput (RPS):** Requests completed per second under concurrent simulated users.

### Hands-On Mini Benchmark in `coffee_learn` (50,000 Synthetic Rows in 3 Seconds!)
Try this right now on your own laptop to **see** a real index speedup with your own eyes:

```sql
-- 1. Generate 50,000 clearly labeled synthetic orders for our practice DB
INSERT INTO pickup_orders (order_id, request_hash, user_id, branch_code, pickup_at, total_cents, is_synthetic, created_at)
SELECT
    gen_random_uuid(),
    md5(g::text) || md5((g + 1)::text),
    CASE WHEN g % 500 = 0 THEN '11111111-1111-4111-8111-111111111111'::uuid ELSE NULL END,
    'valenzuela',
    now() - (g || ' minutes')::interval + interval '30 minutes',
    31500,
    true,
    now() - (g || ' minutes')::interval
FROM generate_series(1, 50000) AS g;

ANALYZE pickup_orders;

-- 2. BEFORE index: watch PostgreSQL do a Seq Scan + Sort
EXPLAIN (ANALYZE, BUFFERS)
SELECT order_id, total_cents, created_at
FROM pickup_orders
WHERE user_id = '11111111-1111-4111-8111-111111111111'
ORDER BY created_at DESC
LIMIT 20;

-- 3. Add the composite index
CREATE INDEX idx_pickup_orders_user_created
ON pickup_orders (user_id, created_at DESC);

ANALYZE pickup_orders;

-- 4. AFTER index: watch it switch to Index Scan and drop Buffers + Execution Time!
EXPLAIN (ANALYZE, BUFFERS)
SELECT order_id, total_cents, created_at
FROM pickup_orders
WHERE user_id = '11111111-1111-4111-8111-111111111111'
ORDER BY created_at DESC
LIMIT 20;
```

---

## 3. Expected Output & Self-Verification

- **BEFORE index:** Plan shows `Seq Scan on pickup_orders`, `Rows Removed by Filter: ~49900`, higher `shared hit` buffer count, and higher `Execution Time`.
- **AFTER index:** Plan switches to `Index Scan using idx_pickup_orders_user_created`, touches only a handful of buffers, and finishes in `< 1 ms`.

---

## 4. Professor Defense Q&A

1. **Q: Why did adding 120 menu items not create a database bottleneck by itself?**
   **A:** 120 rows fits in a couple of memory pages and is filtered in the browser. Real bottlenecks appear on large transactional tables (`pickup_orders`, `order_items`) with hundreds of thousands or millions of rows.
2. **Q: What is the difference between `shared hit` and `shared read` in `EXPLAIN (ANALYZE, BUFFERS)`?**
   **A:** `shared hit` means PostgreSQL read the 8 KB data page from RAM cache; `shared read` means it had to fetch the page from disk. Comparing a cold run before an index against a warm run after an index would be an unfair benchmark.
3. **Q: Why does column order matter in `CREATE INDEX ON pickup_orders (user_id, created_at DESC)`?**
   **A:** B-tree indexes sort by the leftmost column first. Putting `user_id` first narrows the search to one customer's rows, which are then already ordered by `created_at DESC` so `LIMIT 20` stops immediately without sorting.
4. **Q: If indexes make reads faster, why not index every single column?**
   **A:** Every index uses extra disk/RAM and must be updated on every `INSERT`, `UPDATE`, and `DELETE`, which slows down checkout writes and bulk loading.
5. **Q: Why verify row counts and totals after `pg_restore`?**
   **A:** An empty restore or wrong target database can still exit without obvious noise if flags are misconfigured; checking counts, sums, and 0 orphan FKs proves the restored data actually matches the source.

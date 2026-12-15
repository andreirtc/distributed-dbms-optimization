# SQL Benchmarks & Gate 0–1 Performance Plan (Windows 2 — JC)

> **Owner:** JC (`@johncarloesquillo13-hash`) — **Windows 2 (JC)**  
> **Role:** Project Lead, Performance Measurement, Optimization & Monitoring ([Issue #1](https://github.com/andreirtc/distributed-dbms-optimization/issues/1))  
> **Status:** Gate 0 Tool Inventory verified + Gate 1 Option B Draft Methodology (aligned with [Issue #15](https://github.com/andreirtc/distributed-dbms-optimization/issues/15) and [PR #11](https://github.com/andreirtc/distributed-dbms-optimization/pull/11) Option B `20261207_0001`; no fabricated metrics)

---

## 1. Gate 0 Tool Inventory — Windows 2 (JC)

Checked in Windows PowerShell on **2026-12-07**:

| Tool | Status | Observed Version / Path | Notes |
| --- | --- | --- | --- |
| **Git** | Installed | `git version 2.56.0.windows.4` | Verified with `git --version`. |
| **Python** | Installed | `Python 3.13.9` (`C:\Users\Jazel\anaconda3\python.exe`); `pip 25.3` | Installed via Anaconda (outside default PowerShell `PATH`; invoke directly or via Anaconda Prompt). |
| **DBeaver Community** | Installed | `26.2.5` (`C:\Program Files\DBeaver\dbeaver.exe`) | Ready for read-only PostgreSQL connections once LAN roles exist. |
| **Coding Agent** | Active in IDE | Antigravity IDE (Gemini) | CLI tools (`codex`, `claude`, `gemini`, `gh`, `orca`) not installed on `PATH`. |
| **Node.js / npm** | Not installed | `node` / `npm` not found | Optional — only needed if building a React UI for `monitoring/`. |
| **PostgreSQL 18.7** | Local tiny labs only | `psql (PostgreSQL) 18.7` (`C:\Program Files\PostgreSQL\18\bin\psql.exe`) | Used **strictly** for tiny disposable learning labs (`coffee_learn`) and syntax verification (`listen_addresses = 'localhost'`). Per `AGENTS.md` Rule 11, **never** store the Gate 3 bulk dataset or a team DB copy on Windows 2. |

### Windows PowerShell / Anaconda Prompt Verification Commands

```powershell
git --version
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe -c "import psycopg, psutil; print(psycopg.__version__, psutil.__version__)"
& 'C:\Program Files\PostgreSQL\18\bin\psql.exe' --version
```

When setting up the lightweight Python monitoring/benchmark runner environment on Windows 2:

```bat
cd C:\Users\Jazel\Desktop\dbms-project
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip psycopg[binary] psutil
```

---

## 2. Automated Gate 3 Runner (`benchmarks/run_sql_benchmarks.py`)

A read-only Python runner is included at [`../run_sql_benchmarks.py`](../run_sql_benchmarks.py) (enforces `-c default_transaction_read_only=on`, zero `sleep()`, zero fabricated values):

```bat
:: 1. Inspect SQL scenarios without a live database:
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py run --dry-run

:: 2. Capture Act 2 (Before / Unindexed Baseline on 20261207_0001):
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py run --phase baseline --iterations 20

:: 3. Capture Act 3 (After Migration #2 indexes + ANALYZE):
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py run --phase indexed --iterations 20

:: 4. Generate a Markdown Before vs. After comparison table:
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py compare benchmarks\results\<baseline>.json benchmarks\results\<indexed>.json
```

---

## 2. Benchmark Principles & Option B Schema Alignment

1. **Zero fabricated results (`AGENTS.md` Rule 7):** Never use `sleep()`, hardcoded latency cards, or placeholder charts. All measurements come directly from PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)`, `pgbench` / `\timing`, `pg_stat_statements`, Locust CSV exports, and OS instrumentation.
2. **Aligned with PR #11 Option B (`schema/models.py`, Revision `20261207_0001`):**
   - **7 tables total:** 6 core replicated domain tables (`users`, `branches`, `products`, `branch_stock`, `pickup_orders`, `order_items`) + 1 Primary-only table (`user_sessions`).
   - Flexible drink/pastry options live in `products.options_json` (`JSONB`) and `order_items.selected_options` (`JSONB`); `products.category` is a plain `TEXT` column (no `categories` or `option_*` lookup/junction tables).
   - **Migration `20261207_0001` intentionally includes PKs and `UNIQUE` constraints ONLY.** Secondary composite indexes are deferred to **Gate 3 (`0002_*`)** so unindexed baseline plans can be measured honestly.
3. **Coordinate index changes with Michell (#3) & Gate 4 Replicas (#4, #5):**
   - JC designs and runs read-only benchmark workloads; Michell deploys reviewed Alembic migrations on **Windows 3 (Michell)**.
   - **Gate 4 critical rule:** PostgreSQL logical replication copies data, **not indexes**. Every approved Gate 3 index migration (`0002_*`) **must** also be applied via Alembic on **Replica A (Diane)** and **Replica B (Rei)** before Gate 4 read-replica tests, or replicas would fall back to sequential scans.

---

## 3. Measurable Scenarios Across Core Storefront Flows (Option B)

| Flow | How It Runs (Option B Release 1) | Tool Used in Gate 3–4 | Tables Involved | Measurable Metrics |
| --- | --- | --- | --- | --- |
| **1. Products / Search** | `GET /api/v1/catalog` fetches full catalog + `options_json`; storefront filters client-side. Server-side category + stock filtering is benchmarked in SQL Scenario 4. | **Locust** (`GET /api/v1/catalog`) + **`pgbench` / `EXPLAIN`** (Scenario 4) | `products`, `branch_stock` | HTTP `p50`/`p95`/`p99` latency & RPS, payload size, SQL buffer hits, Gate 4 replica read split. |
| **2. Carts** | Storefront builds/validates cart lines in browser state (`1–25` lines, qty `1–12`) before submitting to `POST /api/v1/orders`; FastAPI validates chosen options against `products.options_json`. | **Locust** (`POST /api/v1/orders` valid + invalid payloads) | `products` (`options_json`, `price_cents`) | Validation rejection rate (`422` count/latency) and option-check overhead per line item. |
| **3. Inventory Checks** | Point lookup on `branch_stock`; checkout locks target rows in sorted order (`SELECT ... FROM branch_stock ... ORDER BY product_slug FOR UPDATE`). | **Locust** (concurrent checkout) + **`pg_locks` / `pg_stat_activity`** | `branches`, `branch_stock` | Row-lock wait time, deadlock count (expected `0`), and `409 Conflict` rate on depleted stock. |
| **4. Checkout** | Atomic transaction on `POST /api/v1/orders`: validate `options_json`, lock & debit `branch_stock`, insert `pickup_orders` (nullable `user_id`) + `order_items` (`selected_options` JSONB), or return saved receipt on identical `order_id` + `request_hash` retry. | **Locust** (`POST /api/v1/orders` normal + retry + contention) | `pickup_orders`, `order_items`, `branch_stock`, `users` | Checkout TPS & `p95`/`p99` latency, commit duration, `409` conflict rate, idempotent retry latency (zero duplicate debit). |
| **5. Order History** | **Release 1:** Logged-in `"My Order History"` (`GET /api/v1/me/orders` via server-side `user_sessions` cookie → `WHERE user_id = $1 ORDER BY created_at DESC LIMIT 20`), single receipt (`GET /api/v1/orders/{order_id}`), and branch pickup queue (SQL Scenario 2). | **`pgbench` / `EXPLAIN`** (Scenarios 1 & 2) + **Locust** (`GET /api/v1/me/orders`, `GET /api/v1/orders/{order_id}`) | `pickup_orders`, `branches`, `order_items`, `users`, `user_sessions` | `EXPLAIN (ANALYZE, BUFFERS)` scan type & buffers, `pgbench` median/p95 latency, Locust `p95`/RPS, Gate 4 `replay_lag`. |

---

## 4. Draft SQL Benchmark Scenarios (`workloads.sql`)

All five scenarios live in [`workloads.sql`](workloads.sql) and match [`../run_sql_benchmarks.py`](../run_sql_benchmarks.py) and **Issue #22 Acts 2–3** using **fixed `psql` variables** (`:'as_of'::timestamptz`, `:'target_branch'`, `:'target_user_id'::uuid`, `:'target_product'`, `:'target_category'`) rather than sliding `NOW()` windows.

### Scenario 1 — Customer Order History (`GET /api/v1/me/orders` keyset query)
- **Tables & data needed:** `pickup_orders` (`100K` → `1M+` synthetic rows with realistic user skew), `branches` (`3` rows), `users`.
- **SQL operation:** Matches `backend/orders.py`: filter `pickup_orders` by `user_id = :'target_user_id'::uuid`, join `branches`, `ORDER BY created_at DESC, order_id DESC LIMIT 20`.
- **Expected baseline (`20261207_0001`):** `user_id` is unindexed, forcing a `Seq Scan` / `Parallel Seq Scan` and `Top-N Sort`.
- **Proposed Gate 3 index (Migration #2 — Issue #22):**
  ```sql
  CREATE INDEX idx_pickup_orders_user_created_id
      ON pickup_orders (user_id, created_at DESC, order_id DESC)
      WHERE user_id IS NOT NULL;
  ```
  Partial index skips guest checkout rows (`user_id IS NULL`) while matching `GET /api/v1/me/orders` keyset sort order (`created_at DESC, order_id DESC`).
- **Tool:** `EXPLAIN (ANALYZE, BUFFERS)` + repeated SQL timings (`run_sql_benchmarks.py`) + Locust for `GET /api/v1/me/orders`.

### Scenario 2 — Branch Pickup Queue & 30-Day Recent Orders Lookup (Acts 2–3 Hero Query)
- **Tables & data needed:** `pickup_orders` (`100K`–`1M+`), `branches`.
- **SQL operation:** Filter `pickup_orders` by `branch_code = :'target_branch'` inside a fixed 30-day window ending at `:'as_of'::timestamptz`, `ORDER BY created_at DESC LIMIT 50`.
- **Expected baseline (`20261207_0001`):** `Parallel Seq Scan` + `Sort`.
- **Proposed Gate 3 index (Migration #2 — Issue #22):**
  ```sql
  CREATE INDEX idx_pickup_orders_branch_created
      ON pickup_orders (branch_code, created_at DESC);
  ```

### Scenario 3 — Fixed-Window Branch Sales & Revenue Aggregation
- **Tables & data needed:** `pickup_orders` (`100K`–`1M+`), `order_items` (`200K`–`2M+`), `products` (`29` → `120`).
- **SQL operation:** Aggregate `SUM(oi.quantity)` and revenue grouped by product for `:'target_branch'` over the fixed 30-day window ending at `:'as_of'::timestamptz`.
- **Proposed Gate 3 optimization (Migration #2):** `idx_pickup_orders_branch_created` narrows the branch/date slice before joining `order_items` on its PK `(order_id, line_number)`.

### Scenario 4 — Product-Level Sales Analytics Across Branches (`order_items`)
- **Tables & data needed:** `order_items` (`200K`–`2M+`), `pickup_orders` (`100K`–`1M+`).
- **SQL operation:** Filter `order_items` by `product_slug = :'target_product'` joined to `pickup_orders` over the 30-day window, grouped by `branch_code`.
- **Expected baseline (`20261207_0001`):** `Parallel Seq Scan` / `Seq Scan` on `order_items` (PK starts with `order_id`, not `product_slug`).
- **Proposed Gate 3 index (Migration #2 — Issue #22):**
  ```sql
  CREATE INDEX idx_order_items_product_slug
      ON order_items (product_slug);
  ```

### Scenario 5 — Branch Stock Availability & Category Filter (Read-Replica Path)
- **Tables & data needed:** `products` (`29` → `120`), `branch_stock` (`87` → `360`).
- **Scope note:** Distinct from `GET /api/v1/catalog` (which fetches all products without branch stock). Directly queries `products.category`, `products.options_json`, and `branch_stock.quantity > 0` for `:'target_branch'` and `:'target_category'`.
- **What it measures:** Small-table join efficiency, shared buffer hit ratio, and **Gate 4 read-replica offloading** through Diane's HAProxy read endpoint across Replica A and Replica B.

---

## 5. Repeatable Measurement & `EXPLAIN (ANALYZE, BUFFERS)` Procedure

1. **Pin environment & run metadata before every trial:**
   - Record Git commit SHA, Alembic revision (`alembic current`), PostgreSQL version, synthetic seed, exact row counts, fixed `as_of` timestamp, and PostgreSQL planner settings (`SHOW max_parallel_workers_per_gather;`, `SHOW work_mem;`, `SHOW track_io_timing;`).
2. **Refresh planner statistics & reset statement counters:**
   - Run `ANALYZE;` after bulk loading (before baseline) and again immediately after creating Gate 3 indexes (`0002_*`).
   - Run `SELECT pg_stat_statements_reset();` before each benchmark phase so baseline and indexed metrics never mix.
3. **Separate plan inspection from latency timing:**
   - Use **`EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`** to inspect scan types, rows removed by filter, and `shared hit` / `shared read` / `temp` buffer blocks (note: `EXPLAIN ANALYZE` adds per-node timing overhead).
   - Measure latency distributions with **`pgbench -n -f <scenario>.sql -T 60`** (or **20–30 repeated `\timing` runs**) so reported `median`, `p95`, and `p99` are statistically meaningful (never compute `p95` from 5 runs).
4. **Report cache state honestly:**
   - Restarting the Windows PostgreSQL service clears PostgreSQL `shared_buffers` but **does not** clear the Windows OS filesystem cache. Label the first run after service restart honestly as **"first run after service restart"** (not true cold disk cache unless the host is rebooted), and report warm-cache runs separately.
5. **Safe baseline/indexed comparison & rollback:**
   - Capture **all** unindexed baseline measurements on `20261207_0001` before applying `0002_*`.
   - If baseline re-runs are needed later, test `DROP INDEX` / `CREATE INDEX` on a scratch copy or explicitly target `alembic downgrade 20261207_0001` (never blind `alembic downgrade -1`, and never downgrade Michell's shared Primary without approval + a `pg_dump -Fc` backup).

---

## 6. Why We Run `EXPLAIN (ANALYZE, BUFFERS)` Multiple Times Before and After an Index

Running `EXPLAIN (ANALYZE, BUFFERS)` once can be misleading because the first execution often reads pages from disk (`shared read`) while later executions read cached pages from RAM (`shared hit`), and background OS activity adds timing noise. Repeating the exact same query on the exact same fixed-seed dataset both before and after adding an index—paired with `pgbench` / repeated timing runs—separates cache warmth from real algorithmic improvement, proving via reduced buffer reads and a plan change (`Seq Scan` → `Index Scan`) that the index itself caused the speedup.

---

## 7. DBMS Concepts (Defense Preparation)

- **SQL execution time vs. HTTP latency vs. throughput:**
  - *SQL execution time* (`EXPLAIN ANALYZE` / `pgbench`) measures only PostgreSQL planning and query execution.
  - *HTTP latency* (`p95`/`p99` in Locust) includes Wi-Fi/LAN round-trip time, FastAPI validation, DB connection-pool checkout, SQL execution, and JSON serialization.
  - *Throughput* (RPS/TPS) measures completed work per second under concurrent users and can drop under row-lock contention (`SELECT ... FOR UPDATE` on hot `branch_stock` rows) even when individual queries are fast.
- **Leftmost prefix rule & index write tradeoff:**
  - `CREATE INDEX ON pickup_orders (user_id, created_at DESC)` narrows directly to one user's rows already sorted newest-first; reversing the columns forces scanning across all users' recent dates. Every index also consumes disk/RAM and adds work to `INSERT`/`UPDATE` writes.

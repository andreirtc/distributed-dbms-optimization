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

A read-only Python runner is included at [`../run_sql_benchmarks.py`](../run_sql_benchmarks.py):
- Always strips any conflicting `default_transaction_read_only` / `statement_timeout` flags and appends `-c default_transaction_read_only=on -c statement_timeout=60s` (`application_name=jc_gate3_bench`) with percent-encoded URI options (`quote_via=quote`, never `+`), then verifies `current_setting('transaction_read_only') = 'on'` on the live PostgreSQL session before running any query.
- Connects with `autocommit=True` and `prepare_threshold=None` (recording `conn.prepare_threshold` in metadata) so PostgreSQL never silently switches from custom plans to generic prepared plans after iteration 5.
- Runs timed client round-trip iterations **before** `EXPLAIN (ANALYZE, BUFFERS)` and runs exact `SELECT count(*)` **after** all timings. The first iteration is recorded honestly as `first_run_ms` (note: in a multi-scenario run, only the first scenario touching a table sees empty PostgreSQL `shared_buffers`; to measure isolated post-restart timings for one scenario, run `--scenarios <key>` individually after restarting PostgreSQL).
- Diffs `pg_stat_statements` before/after the run (filtering on full SQL text so catalog/snapshot queries are excluded) and validates Before/After pairs strictly (`--strict` fails on mismatched `server_addr`, `cache_state`, `planner_settings`, `prepare_threshold`, `iterations`, row counts, missing scenarios, `rows_returned == 0`, or missing expected indexes).

### Required Gate 3 Database Load Order (Windows 3 — Michell)
Load `sample_pickup_seed.sql` **before** running `generate_synthetic_orders.py` so demo customer `11111111-1111-4111-8111-000000000001` receives real orders for Scenarios 1a and 1b (otherwise Scenario 1 probes 0 rows!):
```powershell
alembic -c schema\alembic.ini upgrade 20261207_0001   # unindexed Act 2 baseline (apply head for Act 3)
psql -U postgres -d coffee_db -v ON_ERROR_STOP=1 -f schema\fixtures\sample_pickup_seed.sql
py -3 scripts\data\seed_catalog.py --catalog 120
py -3 scripts\data\generate_synthetic_orders.py --stage 100k   # up to 500k / 1m
psql -U postgres -d coffee_db -c "ANALYZE;"
```

### Windows 2 Runner Commands
```bat
:: 1. Inspect SQL scenarios without a live database:
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py run --dry-run

:: 2. Capture Act 2 (Before / Unindexed Baseline on 20261207_0001):
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py run --phase baseline --iterations 20 --fail-on-empty

:: 3. Capture Act 3 (After Migration #2 indexes + ANALYZE):
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py run --phase indexed --iterations 20 --fail-on-empty

:: 4. Strictly validate and generate a Markdown Before vs. After comparison table:
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py compare benchmarks\results\<baseline>.json benchmarks\results\<indexed>.json --strict --markdown-out benchmarks\results\gate3_report.md
```
*(In Gate 4 through HAProxy `:5434`, a single TCP connection stays pinned to one replica. Run once directly against Replica A and once against Replica B, verifying `server_addr` in each JSON artifact.)*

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

## 4. SQL Benchmark Scenarios (`workloads.sql`)

All six scenarios live in [`workloads.sql`](workloads.sql) and match [`../run_sql_benchmarks.py`](../run_sql_benchmarks.py) and **Issue #22 Acts 2–3** using **fixed `psql` variables** (`:'as_of'::timestamptz`, `:'target_branch'`, `:'target_user_id'::uuid`, `:'cursor_created_at'::timestamptz`, `:'cursor_order_id'::uuid`, `:'target_product'`, `:'target_category'`) rather than sliding `NOW()` windows.

### Scenarios 1a & 1b — Customer Order History Page 1 & Page 2 Cursor (`GET /api/v1/me/orders`)
- **Tables & data needed:** `pickup_orders` (`100K` → `1M+` synthetic rows loaded **after** `sample_pickup_seed.sql` so demo user `11111111-1111-4111-8111-000000000001` owns real orders), `branches` (`3` rows), `users`.
- **SQL operation:** Matches `backend/orders.py`:
  - **1a (Page 1):** `WHERE user_id = :'target_user_id'::uuid ORDER BY created_at DESC, order_id DESC LIMIT 20`.
  - **1b (Page 2 Keyset Cursor):** adds `AND (created_at, order_id) < (:'cursor_created_at'::timestamptz, :'cursor_order_id'::uuid)`, exercising the full 3-column keyset index.
- **Expected baseline (`20261207_0001`):** `user_id` is unindexed, forcing a `Seq Scan` / `Parallel Seq Scan` and `Top-N Sort`.
- **Proposed Gate 3 index (Migration #2 — Issue #22):**
  ```sql
  CREATE INDEX idx_pickup_orders_user_created_id
      ON pickup_orders (user_id, created_at DESC, order_id DESC)
      WHERE user_id IS NOT NULL;
  ```
  Partial index skips guest checkout rows (`user_id IS NULL`) while matching `GET /api/v1/me/orders` keyset sort order (`created_at DESC, order_id DESC`).
- **Tool:** `run_sql_benchmarks.py` (client RTT median/IQR + `EXPLAIN (ANALYZE, BUFFERS)`) + Locust for `GET /api/v1/me/orders`.

### Scenario 2 — Branch Pickup Queue & 30-Day Recent Orders Lookup (Acts 2–3 Hero Query)
- **Tables & data needed:** `pickup_orders` (`100K`–`1M+`), `branches`.
- **SQL operation:** Filter `pickup_orders` by `branch_code = :'target_branch'` inside a fixed 30-day window ending at `:'as_of'::timestamptz`, `ORDER BY created_at DESC LIMIT 50`.
- **Expected baseline (`20261207_0001`):** `Parallel Seq Scan` + `Sort`.
- **Proposed Gate 3 index (Migration #2 — Issue #22):**
  ```sql
  CREATE INDEX idx_pickup_orders_branch_created
      ON pickup_orders (branch_code, created_at DESC);
  ```

### Scenario 3 — Fixed-Window Branch Sales & Revenue Aggregation (Selectivity Tradeoff)
- **Tables & data needed:** `pickup_orders` (`100K`–`1M+`), `order_items` (`200K`–`2M+`), `products` (`29` → `120`).
- **SQL operation:** Aggregate `SUM(oi.quantity)` and revenue grouped by product for `:'target_branch'` over the fixed 30-day window ending at `:'as_of'::timestamptz`.
- **Honest DBMS note (verified by `@Ririqt` on 300K rows):** Because `'sta-mesa'` carries 55% of orders and a 30-day window touches a large fraction of the table, PostgreSQL's cost-based optimizer may prefer a `Parallel Seq Scan` + `Hash Join` over random index lookups. We report this honestly as a real-world **index selectivity** lesson rather than hiding it.

### Scenario 4 — Product-Level Sales Analytics Across Branches (`order_items`)
- **Tables & data needed:** `order_items` (`200K`–`2M+`), `pickup_orders` (`100K`–`1M+`).
- **SQL operation:** Filter `order_items` by `product_slug = :'target_product'` joined to `pickup_orders` over the 30-day window, grouped by `branch_code`.
- **Expected baseline (`20261207_0001`):** `Parallel Seq Scan` / `Seq Scan` on `order_items` (PK starts with `order_id`, not `product_slug`).
- **Proposed Gate 3 index (Migration #2 — Issue #22):**
  ```sql
  CREATE INDEX idx_order_items_product_slug
      ON order_items (product_slug);
  ```
  *(Also speeds up the `order_items.product_slug -> products.product_slug` `ON DELETE RESTRICT` FK check! If random heap fetches remain high at 1M+ rows, we can compare against a covering index `ON order_items (product_slug, order_id) INCLUDE (quantity, unit_price_cents)`.)*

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

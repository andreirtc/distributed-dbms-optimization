# SQL Benchmarks & Gate 0–1 Performance Plan (Windows 2 — JC)

> **Owner:** JC (`@jcfe13`) — **Windows 2 (JC)**  
> **Role:** Project Lead, Performance Measurement, Optimization & Monitoring ([Issue #1](https://github.com/andreirtc/distributed-dbms-optimization/issues/1))  
> **Status:** Gate 0 Tool Inventory + Gate 1 Draft Methodology (no fake metrics; awaiting Gate 1 contract approval and Gate 3 bulk dataset)

---

## 1. Gate 0 Tool Inventory — Windows 2 (JC)

Checked on Windows PowerShell on **2026-12-07**:

| Tool | Status | Observed Version / Path | Notes |
| --- | --- | --- | --- |
| **Git** | Installed | `git version 2.56.0.windows.4` | Verified with `git --version`. |
| **DBeaver Community** | Installed | `26.2.5` (`C:\Program Files\DBeaver\dbeaver.exe`) | Ready for read-only PostgreSQL inspection once LAN roles exist. |
| **Python** | Not installed | `py -0p`: `No installed Pythons found!`; `python.exe` points only to Windows Store stub (`%LocalAppData%\Microsoft\WindowsApps\python.exe`) | Install Python **3.12** or **3.13** before Gate 3 metric-collector scripts. |
| **Node.js / npm** | Not installed | `node` / `npm` not found | Optional — only needed if building a React monitoring UI. |
| **Coding Agent** | Active in IDE | Antigravity IDE (Gemini); CLI tools `codex`, `claude`, `gemini`, `gh`, `orca` not found on PATH | Confirm exact IDE/app version if required for Gate 0 screenshots. |
| **PostgreSQL Server** | Intentionally omitted | Not installed locally | Per `AGENTS.md` Rule 11 and Issue #1, avoid storing a full DB or bulk dataset on Windows 2's limited SSD. |

### Windows PowerShell Setup Commands (for Python when ready)

Install Python 3.12 (or 3.13) from <https://www.python.org/downloads/> (enable **"Add python.exe to PATH"** and the `py` launcher), then verify in a new PowerShell window:

```powershell
py -0p
py -3 --version
git --version
```

When setting up the lightweight monitoring/benchmark runner environment in Gate 3 (no local PostgreSQL server needed):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip psycopg[binary]
```

---

## 2. Benchmark Principles & Schema Alignment

1. **Zero fabricated results (`AGENTS.md` Rule 7):** Never use `sleep()`, hardcoded latency cards, or placeholder charts. All timings and buffer counts come directly from PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)`, `pg_stat_statements`, Locust CSV exports, and OS instrumentation.
2. **Aligned with PR #11 (`site-docs/erd.md` & `schema/models.py`):**
   - **Migration `0001` (Gate 1–2)** intentionally defines **only primary keys and `UNIQUE` constraints** (Decision `R5` in PR #11). Secondary composite indexes are deferred to **Gate 3 (`0003_*`)** so baseline runs measure genuine unindexed sequential scans and sort/join bottlenecks.
   - All benchmark queries use **Tier 1 Core Pickup** tables first (`categories`, `products`, `option_groups`, `option_choices`, `product_option_groups`, `branches`, `branch_stock`, `pickup_orders`, `order_items`, `order_item_options`) and filter or tag synthetic rows via `is_synthetic = true`.
3. **Coordinate index changes with Michell (#3):** JC designs and measures workloads; Michell deploys reviewed Alembic migrations on **Windows 3 (Michell)**.

---

## 3. Measurable Scenarios Across Core Storefront Flows (Gate 1 Definition)

Aligned with [PR #12 (`site-docs/api-contract.md`)](https://github.com/andreirtc/distributed-dbms-optimization/pull/12) and [PR #11 (`site-docs/erd.md`)](https://github.com/andreirtc/distributed-dbms-optimization/pull/11), every user flow has explicit measurable metrics distinguishing **Gate 2 (Tier 1 Pickup)** vs. **Gate 3/4 & Tier 2 extensions**:

| Flow | How It Runs Today (Gate 2 Proposal) | Data / Tables Involved | Measurable Metrics |
| --- | --- | --- | --- |
| **1. Products / Search** | `GET /api/v1/catalog` fetches products, options, branches, and pickup slots; the storefront filters locally by text/category. Server-side SQL catalog + availability filtering is benchmarked in `workloads.sql` Scenario 3. | `categories`, `products`, `option_groups`, `option_choices`, `product_option_groups`, `branch_stock` | HTTP `GET /api/v1/catalog` `p50`/`p95`/`p99` latency & RPS (Locust), payload size, SQL `EXPLAIN (ANALYZE, BUFFERS)` join time & buffer hits, Gate 4 replica read split. |
| **2. Carts** | Storefront builds/validates cart lines in browser state (`1–25` lines, qty `1–12`, option choices) before submitting to `POST /api/v1/orders`; no server-side `carts` table in Tier 1 (`0001`). | Client cart payload validated against `products`, `product_option_groups`, `option_choices` at checkout | Invalid-cart rejection rate (`422` count/latency in FastAPI/Locust) and server-side option validation time per checkout line item. |
| **3. Inventory Checks** | Read availability via `branch_stock`; during checkout, lock target rows deterministically with `SELECT ... FROM branch_stock ... ORDER BY product_slug FOR UPDATE`. | `branches`, `branch_stock` (`PK (branch_code, product_slug)`, `CHECK (quantity >= 0)`) | `branch_stock` point-lookup time, row-lock wait time (`pg_stat_activity` / `lock_timeout` / `pg_locks`), and `409 Conflict` rate under concurrent Locust buyers. |
| **4. Checkout** | Atomic transaction on `POST /api/v1/orders`: validate catalog/options, lock & debit `branch_stock`, insert `pickup_orders`, `order_items`, `order_item_options`, or return saved receipt on identical `order_id` + `request_hash` retry. | `pickup_orders`, `order_items`, `order_item_options`, `branch_stock` | `POST /api/v1/orders` TPS & `p95`/`p99` latency, transaction commit time, `409` conflict rate (stock exhaustion or hash mismatch), idempotent retry latency (no duplicate stock debit). |
| **5. Order History** | **Gate 2:** Single-receipt lookup via `GET /api/v1/orders/{order_id}` + branch queue SQL (`workloads.sql` Scenario 1). **Post-Gate 2 (Tier 2):** Customer order history (`WHERE customer_id = $1 ORDER BY created_at DESC LIMIT 20`) if `customers` is approved. | `pickup_orders`, `order_items`, `order_item_options`, `branches` (+ Tier 2 `customers` later) | `GET /api/v1/orders/{order_id}` `p95` latency & `404` rate; `pickup_orders` branch/customer history `EXPLAIN (ANALYZE, BUFFERS)` execution time, `Shared Hit/Read Blocks`, and Gate 4 replica lag (`replay_lag`). |

---

## 4. Draft SQL Benchmark Scenarios (Gate 1 Proposal for Gate 3 Execution)

Full SQL templates live in [`workloads.sql`](workloads.sql).

### Scenario 1 — Branch Pickup Queue & Recent Orders Lookup
- **Target endpoint / feature:** Branch pickup operations & recent-order monitoring (`pickup_orders` joined with `branches`).
- **Tables & data needed:** `pickup_orders`, `branches` at Gate 3 scale (`100K` → `1M+` synthetic orders across `sta-mesa`, `valenzuela`, `quezon-city` with realistic skew and time spread).
- **SQL operation:** Filter by `branch_code = 'sta-mesa'` and a recent `created_at` window, `ORDER BY created_at DESC LIMIT 25`.
- **Expected baseline bottleneck (`0001`):** `pickup_orders` only has `PK (order_id)` and no index on `(branch_code, created_at)`. PostgreSQL must perform a `Seq Scan` on `pickup_orders` followed by a `Sort` (`top-N heapsort`), reading large numbers of heap pages.
- **Proposed Gate 3 optimization (`0003`):**
  ```sql
  CREATE INDEX idx_pickup_orders_branch_created_at
      ON pickup_orders (branch_code, created_at DESC);
  ```
  Expected plan shift: `Seq Scan` + `Sort` → `Index Scan` (or `Index Only Scan` with `INCLUDE`) stopping after 25 matching rows.
- **Metrics captured:** `Execution Time` (ms), `Planning Time` (ms), `Shared Hit/Read Blocks`, scan node type, rows removed by filter.

### Scenario 2 — Time-Windowed Product Sales & Revenue Aggregation
- **Target endpoint / feature:** Storefront/admin sales summary across order lines (`order_items` + `pickup_orders` + `products` + `categories`).
- **Tables & data needed:** `pickup_orders` (`100K`–`1M+`), `order_items` (`200K`–`2M+`), `products` (`29` → `120`), `categories` (`5`).
- **SQL operation:** Aggregate total units sold (`SUM(oi.quantity)`) and total revenue (`SUM(oi.quantity * oi.unit_price_cents)`) grouped by product and category for a 30-day window at a specific branch (`sta-mesa`), ordered by revenue descending.
- **Expected baseline bottleneck (`0001`):** Neither `pickup_orders(branch_code, created_at)` nor `order_items(product_slug)` has a secondary index in `0001`. PostgreSQL performs full sequential scans and large hash joins/aggregations across all historical rows, risking `temp_blks_written` if `work_mem` spills.
- **Proposed Gate 3 optimization (`0003`):**
  - Composite index on `pickup_orders (branch_code, created_at DESC)` to prune the branch + date slice.
  - Covering/composite index on `order_items (order_id, product_slug) INCLUDE (quantity, unit_price_cents)` or `(product_slug, order_id)` depending on selectivity measured in `EXPLAIN`.
- **Metrics captured:** `Execution Time`, `Shared Hit/Read Blocks`, `Temp Read/Written Blocks`, join strategy (`Hash Join` vs. `Nested Loop` / `Index Only Scan`), `pg_stat_statements` mean/stddev time.

### Scenario 3 — Branch Catalog Availability & Customization Lookup (`GET /api/v1/catalog` Read Path)
- **Target endpoint / feature:** Storefront catalog + branch stock availability (`products`, `categories`, `product_option_groups`, `option_groups`, `option_choices`, `branch_stock`).
- **Tables & data needed:** `29` → `120` products, `5` categories, `8` option groups, `22+` choices, `3` branches (`87` → `360` `branch_stock` rows).
- **SQL operation:** Fetch ordered products in a category joined with current `branch_stock.quantity` for `'sta-mesa'` and allowed option groups/choices.
- **What this measures (honest scope):** Because catalog tables stay small (`<= 120` products), this is **not** a big-table sequential scan demo. Instead, it measures **multi-table join efficiency, shared buffer hit ratio, and HTTP/DB behavior under concurrent Locust load**—and in **Gate 4**, serves as the primary **read-replica offload** query routed through HAProxy's read endpoint (`Diane`) across Replica A (`Diane`) and Replica B (`Rei`).
- **Metrics captured:** `EXPLAIN (ANALYZE, BUFFERS)` execution/planning time, `pg_stat_statements` calls/mean time, Locust `GET /api/v1/catalog` `p50`/`p95`/`p99` latency and RPS, and Gate 4 read connection counts per replica.

### Deferred Scenario 4 (Tier 2 — Only If Customer Accounts Are Approved Post-Gate 2)
- **Query:** Customer order history (`SELECT ... FROM pickup_orders WHERE customer_id = $1 ORDER BY created_at DESC LIMIT 20`).
- **Status:** Deferred until Tier 2 `customers` and `pickup_orders.customer_id` are approved in a future migration (`0002+`).

---

## 5. Repeatable Measurement & `EXPLAIN (ANALYZE, BUFFERS)` Procedure

1. **Pin environment metadata before every run:**
   - Record Git commit hash, Alembic revision (`alembic current`), PostgreSQL version, seed (`20261128` or Gate 3 bulk seed), row counts per table, and host hardware/Wi-Fi state.
2. **Isolate SQL runs from concurrent HTTP traffic:**
   - Ensure Locust and browser traffic are stopped while running isolated `EXPLAIN (ANALYZE, BUFFERS)` trials.
3. **Run warm-up + repeated trials (minimum 5 timed iterations per query):**
   - Record **Run 0 (cold/initial)** separately from **Runs 1–5 (warm shared buffers)** and report **min / median / mean / p95 / max** instead of a single lucky run.
4. **Export raw JSON plans directly from PostgreSQL:**
   ```sql
   EXPLAIN (ANALYZE, BUFFERS, VERBOSE, FORMAT JSON)
   <query>;
   ```
   Save each run's JSON plan and `pg_stat_statements` snapshot with a run tag (e.g., `baseline_0001_run1.json` vs. `indexed_0003_run1.json`).
5. **Reversibility check:**
   - Verify after Michell's `alembic upgrade head` (`0003`) that `alembic downgrade -1` restores `0001` cleanly if baseline measurements must be re-run.

---

## 6. DBMS Concepts (Defense Preparation)

- **Query execution time vs. HTTP latency vs. throughput:**
  - *SQL execution time* is only the time PostgreSQL spends planning and executing a query (`EXPLAIN ANALYZE`).
  - *HTTP latency* (`p95`/`p99` in Locust) includes Wi-Fi/LAN round-trip time, FastAPI request parsing/validation, DB connection pool checkout, SQL execution, and JSON serialization.
  - *Throughput* (requests/sec or TPS) is the total completed requests per unit time under concurrency; a single fast query can still suffer poor throughput under lock contention (`SELECT ... FOR UPDATE` on hot `branch_stock` rows) or connection-pool exhaustion.
- **Why `BUFFERS` matters alongside `ANALYZE`:**
  - Timings vary with CPU load and OS cache; `Shared Hit Blocks` vs. `Shared Read Blocks` proves *why* an index reduced I/O work.

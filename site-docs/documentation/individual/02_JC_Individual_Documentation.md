# Individual Technical Documentation — JC

## Project Lead, SQL Workload Benchmarking & Live Distributed Monitoring Dashboard

| Field | Specification |
| --- | --- |
| **Team Member** | JC (Project Lead) |
| **Assigned Hardware Node** | Windows 2 (`192.168.1.102`, Subnet `192.168.1.0/24`, Gateway `192.168.1.1`) |
| **Bound Monitoring Endpoint** | `http://192.168.1.102:8050` (Standalone Zero-Node Live Operations Dashboard) |
| **Primary Responsibilities** | Project Lead Governance & PR Approvals, SQL Benchmark Methodology, Automated Read-Only Runner (`run_sql_benchmarks.py` & `compare --strict`), Standalone Live Monitoring Dashboard & `psutil` Node Agent |
| **Merged Pull Requests** | PR #14, PR #32, PR #39, PR #40 (plus Project Lead review/merge governance across Gates 1–5) |
| **Project Title** | Distributed Coffee Shop & Bakehouse DBMS (`kro.`) |
| **Date** | December 19, 2026 |

---

## Part A — Whole-System Distributed DBMS Mastery

### A.1 Six-Laptop Offline Architecture & Project Governance

The `kro.` Distributed Coffee Shop & Bakehouse DBMS operates entirely offline across six laptops linked via a dedicated PLDT FiberHome HG6245D router (`192.168.1.0/24`, mask `255.255.255.0`, gateway `192.168.1.1`). Zero cloud databases, zero external telemetry collectors, and zero simulated performance delays exist anywhere in the system. Ralph (`192.168.1.106`, Chromebook) generates HTTP storefront traffic and Locust load against Menard's Windows 1 HTTPS application server (`https://192.168.1.36:8443`). Menard routes write and critical-read SQLAlchemy pools to Diane's HAProxy write listener (`192.168.1.105:5433` -> Michell's Primary PostgreSQL 18.7 on Windows 3 at `192.168.1.38:5432`) and read-only catalog pools to Diane's HAProxy read listener (`192.168.1.105:5434` -> balanced across Diane's Replica A on `192.168.1.105:5432` and Rei's Replica B on Windows 4 at `192.168.1.104:5432`). My laptop, Windows 2 (`192.168.1.102`), runs all SQL benchmarks and hosts the read-only operations dashboard (`:8050`), observing all three PostgreSQL nodes and HAProxy's `:8404/stats;csv` endpoint without ever storing a bulk database copy locally (honoring `AGENTS.md` Rule 11 SSD conservation).

### A.2 Option B Seven-Table Relational Schema & Design Discipline

During Gate 1 contract lock, all six members reviewed and approved **Option B** (`schema/models.py`, Alembic `20261207_0001`), consolidating an over-normalized ten-table draft into **seven tables**: `users`, `user_sessions` (Primary-only), `branches` (`'sta-mesa'`, `'valenzuela'`, `'quezon-city'`), `products`, `branch_stock`, `pickup_orders`, and `order_items`. Removing five separate category and option lookup tables eliminated multi-table catalog joins by storing option schemas in `products.options_json` (`JSONB`) and immutable purchase-time selections, product names, and integer centavo prices inside `order_items`. Foreign keys enforce `ON DELETE RESTRICT` across all operational and historical tables, reserving `ON DELETE CASCADE` exclusively for ephemeral `user_sessions`. Every primary key uses UUIDs or natural/composite keys with zero PostgreSQL sequences, ensuring clean logical replication compatibility.

### A.3 ACID Concurrency Control & Defense-in-Depth Security

Menard's checkout route executes inside a single PostgreSQL transaction protected by `SET LOCAL lock_timeout = '2s'`, per-UUID `pg_advisory_xact_lock`, SHA-256 `request_hash` idempotency, server-side pricing (`ConfigDict(extra="forbid")`), and deterministic `SELECT ... FROM branch_stock ... ORDER BY product_slug FOR UPDATE` locking to eliminate overselling and circular deadlocks. Michell's `setup_roles.sql` enforces four least-privilege roles (`coffee_app`, `coffee_readonly`, `jc_monitor`, `replicator`), restricting `jc_monitor` to read-only access plus `pg_monitor` membership while blocking `users.email`, `users.password_hash`, and `user_sessions`. Application authentication combines Argon2id hashing, `HttpOnly` SHA-256 sessions, zero-PII guest receipt tokens (`X-Guest-Receipt-Token`), and LAN HTTPS plus `STOREFRONT_ORIGIN` validation.

### A.4 Gate 3 Scientific Benchmarking & Verified Performance Results

After Ralph's `COPY ... FROM STDIN` generator (`--stage 1m`) loaded **3,000,556 core rows** (`1,000,005` `pickup_orders`, `1,950,066` `order_items`, `50,002` `users`, `120` `products`, `360` `branch_stock`, `3` `branches`, `0` violations on `verify_integrity.sql`) onto Windows 3, we executed a strictly controlled before/after experiment comparing unindexed baseline `20261207_0001` against Michell's three composite/partial B-Tree indexes in Migration `#2` (`20261218_0002`: `idx_pickup_orders_branch_created`, `idx_pickup_orders_user_created_id`, `idx_order_items_product_slug`) plus `ANALYZE`.

| Scenario | Plan Transition (Before -> After) | SQL Exec (Before -> After) | SQL Speedup | Client RTT (Before -> After) | RTT Speedup | 8 KB Pages (Before -> After) |
| --- | --- | --- | ---: | --- | ---: | --- |
| **1a: User Orders Page 1** | `Parallel Seq Scan` -> `Index Scan` | `69.874` -> `0.052 ms` | **1,343×** | `83.60` -> `5.68 ms` | **14.71×** | `23,828` -> `28` |
| **1b: User Orders Page 2** | `Parallel Seq Scan` -> `Index Scan` | `92.417` -> `0.172 ms` | **537×** | `100.29` -> `5.09 ms` | **19.69×** | `23,831` -> `29` |
| **2: Branch 30d Recent** | `Parallel Seq Scan` -> `Index Scan` | `131.723` -> `0.079 ms` | **1,667×** | `136.48` -> `6.48 ms` | **21.07×** | `23,817` -> `55` |
| **3: Branch 30d Revenue** | `Parallel Seq Scan` -> `Parallel Seq Scan` | `307.352` -> `319.026 ms` | **0.98×** | — | **0.98×** | `61,924` -> `61,956` |
| **4: Product Analytics** | `Parallel Seq Scan` -> `Bitmap Index Scan` | `243.898` -> `219.140 ms` | **1.06×** | — | **1.06×** | `61,905` -> `38,139` |
| **5: Branch Stock Control** | `Seq Scan` -> `Seq Scan` | `0.099` -> `0.101 ms` | **0.98×** | — | — | `14` -> `14` |

Corroborated end-to-end by Ralph's 150-user Locust run (`-u 150 -r 15 --tags history --reset-stats -t 60s`), `GET /api/v1/me/orders (page 1)` median latency fell from **`5,300 -> 2,300 ms` (2.3×)**, p95 fell from **`6,000 -> 3,200 ms`**, max fell from **`7,481 -> 3,600 ms`**, and completed requests doubled (`685 -> 1,476` page-1, `1,373 -> 2,950` total, `~61.5 req/s`, `0` errors), revealing an honest bottleneck shift to Windows 1's single Uvicorn/TLS worker once SQL execution dropped to `0.052 ms`.

### A.5 Gate 4–5 Replication, Load Balancing, Failover & Backup Verification

Primary publishes the 6 domain tables (`coffee_pub`, excluding `user_sessions` and `alembic_version`) to `sub_replica_a` and `sub_replica_b` (`state = 'streaming'`, `0 B` lag). HAProxy routes writes to `:5433` and balances unpooled reads at an exact 50/50 split on `:5434` (`verify_read_split.sh`) using L4 TCP health checks (`check inter 2s fall 2 rise 2`) compatible with `scram-sha-256`. Stopping Replica B verified `50/50 -> 100/0 -> 50/50` failover with 6 honest transient `503`s inside the ~4-second detection window, WAL slot buffering on Primary, and zero-loss catch-up to `0 B` lag upon restart. Rei's `coffee_db_backup_restore.ps1` independently confirmed `pg_dump -Fc` / `pg_restore -j 4` recovery with identical row-hash fingerprints and `0` integrity violations.

---

## Part B — Individual Role, Ownership, Deliverables & Technical Walkthrough

### B.1 Hardware Node, Network Allocation & Project Lead Scope

Operating on **Windows 2 (`192.168.1.102`)**, I served two integrated responsibilities: (1) **Project Lead** coordinating cross-member contract lock, schema/API review gates, and Pull Request merges across all 47 PRs; and (2) **Performance Measurement & Live Monitoring Owner** responsible for scientifically valid SQL benchmarking (`benchmarks/run_sql_benchmarks.py`, `benchmarks/sql/`) and the standalone real-time cluster operations dashboard (`monitoring/`). Because Windows 2 has limited SSD capacity (`AGENTS.md` Rule 11), all measurements execute remotely over the LAN via the least-privilege `jc_monitor` role without ever copying the 3M-row dataset locally.

### B.2 Owned Files & Engineering Deliverables

| Path | Merged PR | Functional Responsibility |
| --- | --- | --- |
| `benchmarks/sql/workloads.sql` | PR #14, PR #32 | Six standardized Option B SQL workload scenarios (1a, 1b, 2, 3, 4, 5) with fixed parameters (`target_user_id`, `target_branch`, `as_of`, `target_product`, `target_category`) for repeatable `EXPLAIN (ANALYZE, BUFFERS)` captures. |
| `benchmarks/run_sql_benchmarks.py` | PR #32, PR #39 | Fail-closed read-only Python SQL benchmark harness and strict `compare --strict` comparator verifying identical server, row counts, planner settings, `prepare_threshold`, Alembic revision transition, and expected index usage. |
| `benchmarks/tests/test_run_sql_benchmarks.py` | PR #32, PR #39 | Automated offline unit tests validating DSN normalization, read-only session guards, plan extraction, and `--strict` failure gates (including C6 baseline index pollution detection). |
| `monitoring/app.py` | PR #40 | Standalone zero-Node `ThreadingHTTPServer` (`:8050`) serving the offline `kro.` dashboard UI, `/health`, `/api/monitor/snapshot`, and `/api/monitor/benchmarks` with strict CSP and `Cache-Control: no-store` headers. |
| `monitoring/collector.py` | PR #40 | Multi-threaded read-only live telemetry collector polling Primary, Replica A, Replica B (`pg_stat_replication`, `pg_replication_slots`, `pg_stat_subscription`, `pg_stat_statements`, `pg_stat_database`), HAProxy `:8404/stats;csv`, and optional `node_agent.py` endpoints; derives wire events strictly from observed counter deltas. |
| `monitoring/node_agent.py` | PR #40 | Lightweight Prometheus-style `psutil` HTTP agent reporting real host CPU %, RAM %, disk read/write MB/s, and network KB/s deltas across participating laptops. |
| `monitoring/static/{index.html,dashboard.js,styles.css}` | PR #40 | 100% offline light-mode live operations console visualizing node health, replication lag bytes, HAProxy 50/50 split, live failover transitions, and saved Gate 3 benchmark comparisons. |
| `monitoring/tests/test_monitoring.py` | PR #40 | Automated tests validating CSV parsing, read-only DSN clamping, credential masking, timeout handling, and zero-fake-metric invariants. |

### B.3 Operational Commands & Verification Procedures (Windows 2 PowerShell / Anaconda)

```powershell
# 1. Dry-run SQL scenarios without touching a live database
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py run --dry-run

# 2. Capture Gate 3 BEFORE (20261207_0001) and AFTER (20261218_0002) artifacts against Michell's Primary
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py run `
    --dsn $env:JC_BENCH_DSN --label baseline_0001 --cache-state warm --iterations 20 `
    --out artifacts\baseline.json

.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py run `
    --dsn $env:JC_BENCH_DSN --label indexed_0002 --cache-state warm --iterations 20 `
    --out artifacts\indexed.json

# 3. Validate fair A/B comparison strictly (fails on any drift -> observed: Warnings: 0 STRICT PASS)
.\.venv\Scripts\python.exe -B benchmarks\run_sql_benchmarks.py compare `
    artifacts\baseline.json artifacts\indexed.json --strict

# 4. Launch standalone Gate 4-5 live monitoring dashboard on Windows 2 (:8050)
.\.venv\Scripts\python.exe -B monitoring\app.py --host 192.168.1.102 --port 8050

# 5. Execute offline benchmark and monitoring regression unit tests
.\.venv\Scripts\python.exe -B -m unittest discover -s benchmarks/tests -v
.\.venv\Scripts\python.exe -B -m unittest discover -s monitoring/tests -v
```

### B.4 Specific Engineering Problems Solved & Edge Cases Handled

1. **Preventing Silent Prepared-Plan Switching (`prepare_threshold=None`):** By default, `psycopg 3` automatically creates server-side prepared statements after 5 executions, which can cause PostgreSQL to switch from custom parameter-aware plans to generic plans mid-benchmark and skew latencies. Explicitly configuring `prepare_threshold=None` and recording `plan_cache_mode` kept all 20 iterations methodologically identical.
2. **RFC-3986 Percent Encoding of libpq `options` (`quote_via=quote`):** Standard URL encoders convert spaces inside PostgreSQL `options=-c default_transaction_read_only=on` into `+`, which `libpq` rejects. Both `run_sql_benchmarks.py` and `monitoring/collector.py` strip conflicting flags and re-encode spaces strictly as `%20` while verifying `current_setting('transaction_read_only') = 'on'` on the live connection (fail-closed read-only guard).
3. **Detecting Polluted Baselines (`compare --strict` Check C6):** During Issue #36 review, we identified the risk of accidentally capturing a "baseline" when Gate 3 indexes already existed or when row counts differed between runs. In PR #39, I added Check C6 to `compare --strict`, inspecting `alembic_version`, `pg_indexes`, row counts, `server_addr`, and `planner_settings` so any uncontrolled A/B run immediately fails validation.
4. **Resilient Monitoring During Live Node Outages:** When Rei stopped Replica B on camera, a naive synchronous poller would block the entire dashboard waiting on dead TCP sockets. Following Rei's PR #40 review feedback, I configured short bounded connect timeouts (`<= 3 s`), TCP keepalives, concurrent `ThreadPoolExecutor` polling with explicit wait timeouts, secret masking in logs, and clean counter-window resets so the dashboard stays live at 2-second cadence throughout outages.
5. **Zero-Node Offline Deployment:** Because Windows 2 did not have Node.js installed at Gate 0, I engineered the entire live monitoring UI using Python standard library `ThreadingHTTPServer` plus pure offline HTML/CSS/SVG/JS, eliminating build chains and external CDNs completely.

### B.5 Five Core DBMS Concepts Mastered Through This Role

1. **Cost-Based Query Planning & Selectivity Limits:** Interpreting `EXPLAIN (ANALYZE, BUFFERS)` trees and proving honestly through Scenario 3 (`307.352 -> 319.026 ms`, `0.98×`) why B-Tree indexes lose to Parallel Sequential Scan + Hash Join when a predicate matches a high fraction (~55%) of table rows.
2. **Buffer I/O Accounting vs. Network RTT:** Distinguishing server-side execution time (`69.874 -> 0.052 ms`, driven by reducing 8 KB page touches from `23,828` to `28`) from client round-trip time (`83.60 -> 5.68 ms`, bounded by Wi-Fi latency and protocol framing).
3. **PostgreSQL Instrumentation Catalogs (`pg_monitor`):** Leveraging `pg_stat_statements`, `pg_stat_replication`, `pg_replication_slots`, and `pg_stat_subscription` via a non-superuser `jc_monitor` role to observe WAL byte lag (`pg_wal_lsn_diff`), retained slot WAL, and per-query buffer hits without exposing customer PII.
4. **Scientific Experimental Controls in DBMS Benchmarking:** Controlling warm/cold cache ordering, measuring `first_run_ms` separately, excluding `count(*)` from timed loops, pinning `prepare_threshold=None`, and enforcing automated `--strict` metadata invariants across baseline/optimized pairs.
5. **Real-Time Observability of Distributed Failover:** Correlating HAProxy CSV backend state (`UP`/`DOWN`, `stot`, `scur`) with PostgreSQL replication slot status and `psutil` OS counters to observe `50/50 -> 100/0 -> 50/50` failover empirically rather than assuming it succeeded.

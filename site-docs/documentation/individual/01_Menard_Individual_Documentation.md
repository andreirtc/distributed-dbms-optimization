# Individual Technical Documentation — Menard

## FastAPI Application Backend, Transactional Checkout, Security & Storefront Hosting

| Field | Specification |
| --- | --- |
| **Team Member** | Menard |
| **Assigned Hardware Node** | Windows 1 (`192.168.1.36`, Subnet `192.168.1.0/24`, Gateway `192.168.1.1`) |
| **Bound Application Endpoint** | `https://192.168.1.36:8443` (Uvicorn + FastAPI + Offline `kro.` Storefront) |
| **Primary Responsibilities** | Gate 1 API Contract, Gate 2 FastAPI Backend & Checkout ACID Transactions, Authentication & Security Controls, Gate 4 Dual Read/Write Pool Routing, LAN HTTPS Hosting |
| **Merged Pull Requests** | PR #12, PR #24, PR #44 |
| **Project Title** | Distributed Coffee Shop & Bakehouse DBMS (`kro.`) |
| **Date** | December 19, 2026 |

---

## Part A — Whole-System Distributed DBMS Mastery

### A.1 Six-Laptop Offline Distributed Architecture

The `kro.` coffee shop and bakehouse database application is deployed across six physical laptops operating on an isolated offline PLDT FiberHome HG6245D wireless local area network (`192.168.1.0/24`, subnet mask `255.255.255.0`, gateway `192.168.1.1`) with zero cloud-hosted databases or external web dependencies. Client browsers and Ralph's Locust load generator (`192.168.1.106`) connect over LAN HTTPS (`:8443`) to my application host on Windows 1 (`192.168.1.36`), which serves both the bundled storefront HTML and the FastAPI REST API. Rather than connecting directly to individual database nodes in Gate 4, FastAPI separates traffic across two SQLAlchemy connection pools routed through Diane's HAProxy Layer-4 TCP proxy on MacBook M2 (`192.168.1.105`): write and critical-read connections target `:5433` (`pg_primary`, forwarding to Michell's Primary PostgreSQL 18.7 on Windows 3 at `192.168.1.38:5432`), while catalog read connections target `:5434` (`pg_read`, round-robin load-balanced across Diane's Replica A on `192.168.1.105:5432` and Rei's Replica B on Windows 4 at `192.168.1.104:5432`). JC operates the Project Lead benchmark runner and standalone read-only monitoring dashboard (`http://192.168.1.102:8050`) from Windows 2, polling all three database nodes and HAProxy's `:8404/stats;csv` endpoint in real time.

### A.2 Option B Seven-Table Relational Schema & Controlled Denormalization

Following faculty guidance against unnecessary 2NF–5NF over-normalization, the team consolidated an early ten-table draft into **Option B: seven relational tables** (`users`, `user_sessions`, `branches`, `products`, `branch_stock`, `pickup_orders`, and `order_items`), dropping five separate category and option-lookup tables in favor of PostgreSQL `JSONB`. Six core domain tables participate in logical replication (`coffee_pub`), while `user_sessions` remains strictly **Primary-only** so ephemeral authentication cookies never create replication churn or expose session hashes on replicas. Three fixed pickup branches (`'sta-mesa'`, `'valenzuela'`, `'quezon-city'`) combine with 120 menu items to form 360 lockable `(branch_code, product_slug)` rows in `branch_stock`. All prices and totals are stored as exact integer centavos (`price_cents`, `unit_price_cents`, `total_cents`) to prevent floating-point rounding discrepancies.

Controlled denormalization preserves both query efficiency and accounting immutability: `products.options_json` defines valid customization choices and surcharges, while `order_items` snapshots `product_name`, `unit_price_cents`, and `selected_options` (`JSONB`) at purchase time so later catalog edits never alter historical receipts. All domain foreign keys enforce `ON DELETE RESTRICT` to protect financial history, whereas `user_sessions.user_id` uses `ON DELETE CASCADE` for transient session cleanup. Every table uses UUID or composite keys with zero PostgreSQL sequences, avoiding sequence drift across replicas.

### A.3 Concurrency Control, Security & Least-Privilege Access

Checkout integrity is guaranteed by ACID transactions combined with deterministic row locking (`SELECT ... FROM branch_stock WHERE branch_code = :branch AND product_slug IN (:slugs) ORDER BY product_slug FOR UPDATE`). Locking inventory rows in globally sorted `product_slug` order eliminates circular deadlocks under overlapping multi-item carts while preventing overselling alongside PostgreSQL's `CHECK (quantity >= 0)`. Security follows defense-in-depth across four least-privilege PostgreSQL roles (`coffee_app`, `coffee_readonly`, `jc_monitor`, `replicator`), Argon2id password hashing, `HttpOnly` SHA-256 session cookies (`kro_session`), zero-PII guest receipt tokens (`X-Guest-Receipt-Token`), server-side price recalculation with `extra="forbid"`, and strict LAN HTTPS plus `STOREFRONT_ORIGIN` validation.

### A.4 Gate 3 Indexing & Verified Benchmark Outcomes

Using Ralph's streaming `COPY ... FROM STDIN` generator (`--stage 1m`), Michell loaded **3,000,556 core rows** (`1,000,005` `pickup_orders`, `1,950,066` `order_items`, `50,002` `users`, `120` `products`, `360` `branch_stock`, `3` `branches`) with `0` violations on `verify_integrity.sql`. After baseline measurements at Alembic `20261207_0001`, Michell applied Migration `#2` (`20261218_0002`), creating three composite/partial B-Tree indexes (`idx_pickup_orders_branch_created`, `idx_pickup_orders_user_created_id`, `idx_order_items_product_slug`) and running `ANALYZE`.

| Benchmark Layer & Scenario | Before (`20261207_0001`) | After (`20261218_0002`) | Observed Impact & DBMS Insight |
| --- | --- | --- | --- |
| **SQL 1a — User Orders Page 1** | `69.874 ms` (`23,828` pages) | `0.052 ms` (`28` pages) | **1,343× SQL speedup** (`14.71×` client RTT `83.60 -> 5.68 ms`) via partial B-Tree `Index Scan`. |
| **SQL 1b — User Orders Page 2** | `92.417 ms` (`23,831` pages) | `0.172 ms` (`29` pages) | **537× SQL speedup** (`19.69×` client RTT `100.29 -> 5.09 ms`) on keyset cursor `(created_at, order_id)`. |
| **SQL 2 — Branch 30d Recent** | `131.723 ms` (`23,817` pages) | `0.079 ms` (`55` pages) | **1,667× SQL speedup** (`21.07×` client RTT `136.48 -> 6.48 ms`) stopping after 50 newest entries. |
| **SQL 3 — Branch 30d Revenue** | `307.352 ms` (`61,924` pages) | `319.026 ms` (`61,956` pages) | `0.98×` — honest selectivity tradeoff where scanning ~55% of orders favors Seq Scan + Hash Join. |
| **SQL 4 — Product Analytics** | `243.898 ms` (`61,905` pages) | `219.140 ms` (`38,139` pages) | `1.06×` via `Bitmap Index Scan`, cutting buffer page reads by 38.4%. |
| **SQL 5 — Branch Stock Control** | `0.099 ms` (`14` pages) | `0.101 ms` (`14` pages) | `Seq Scan -> Seq Scan` control on 360-row table (`Warnings: 0 (STRICT PASS)`). |
| **Locust 150-User HTTP (Page 1)** | Median `5,300 ms`, p95 `6,000 ms`, `685` reqs | Median `2,300 ms`, p95 `3,200 ms`, `1,476` reqs | **2.3× median speedup**, max `7,481 -> 3,600 ms`, `1,373 -> 2,950` total (`~61.5 req/s`, `0` errors); bottleneck shifted to single Uvicorn/TLS worker. |

### A.5 Gate 4–5 Replication, Failover & Disaster Recovery

Primary streams WAL changes from its explicit 6-table `coffee_pub` publication to `sub_replica_a` and `sub_replica_b` at `0 B` lag; DDL and sequences do not replicate automatically, so migrations are applied identically on every node. HAProxy balances unpooled read TCP connections at an exact 50/50 alternating ratio (`verify_read_split.sh`) using L4 TCP probes (`check inter 2s fall 2 rise 2`) to preserve strict `scram-sha-256`. Stopping Replica B demonstrated live failover (`50/50 -> 100/0 -> 50/50`) with 6 honest transient `503`s during the ~4-second probe window cleanly recovered via `pool_pre_ping=True`, followed by zero-loss WAL catch-up on restart. Independently, Rei's `coffee_db_backup_restore.ps1` proves disaster recovery using `pg_dump -Fc`, `pg_restore -j 4`, full column-hash fingerprinting, and `verify_integrity.sql` (`0` violations).

---

## Part B — Individual Role, Ownership, Deliverables & Technical Walkthrough

### B.1 Hardware Node, Network Allocation & Scope

As the owner of **Windows 1 (`192.168.1.36`)**, I own the entire application tier (`backend/` and `site-docs/api-contract.md`) and host Ralph's compiled offline `kro.` storefront (`frontend/dist/index.html`) on the same HTTPS origin (`https://192.168.1.36:8443`). Serving the storefront and API from a single origin allows the browser to transmit `HttpOnly` session cookies (`credentials: "same-origin"`) without introducing cross-origin resource sharing (CORS) attack surfaces.

### B.2 Owned Files & Engineering Deliverables

| Path | Merged PR | Functional Responsibility |
| --- | --- | --- |
| `site-docs/api-contract.md` | PR #12 | Locked Gate 1 REST API specification: endpoint paths, status codes (`200`, `401`, `403`, `404`, `409`, `422`, `429`, `503`), zero-based option-index contract, guest receipt token protocol, and retry semantics. |
| `backend/database.py` | PR #24, PR #44 | SQLAlchemy 2.x `open_engine()` factory enforcing `postgresql+psycopg`, `hide_parameters=True`, `pool_pre_ping=True`, `pool_timeout=5`, `connect_timeout=5`, `statement_timeout=5s`, and `default_transaction_read_only=on` for the Gate 4 read engine. |
| `backend/main.py` | PR #12, PR #24, PR #44 | FastAPI application factory (`create_app`), dual engine lifespan management (`WRITE_DATABASE_URL` / `READ_DATABASE_URL`), storefront static delivery (`/`), liveness (`/health`) vs. DB readiness (`/api/v1/health`), safe `422`/`503` exception handlers, and `Cache-Control: no-store` middleware. |
| `backend/auth.py` | PR #24 | Argon2id password hashing (`time_cost=2`, `memory_cost=19456`, `parallelism=1`), constant-work `dummy_hash`, `AuthLimiter` (20 req/60s), `kro_session` `HttpOnly` cookie issuance/revocation, `require_private_transport`, and `require_storefront_origin`. |
| `backend/orders.py` | PR #24, PR #44 | Read-only catalog endpoint (`GET /api/v1/catalog`), strict Pydantic `Checkout`/`CartLine` validation (`extra="forbid"`), server-side `price_lines()`, ACID transactional checkout with `pg_advisory_xact_lock` + sorted `FOR UPDATE` (`_lock_and_deduct`), idempotent retry handler, authorized receipt lookup, and keyset-paginated `GET /api/v1/me/orders`. |
| `backend/test_api.py` | PR #24, PR #44 | Automated regression suite covering authentication, receipt ownership isolation, client-price rejection, concurrent stock locking, rollback on lock timeout, stale cookie clearing, and Gate 4 read/write pool routing. |
| `backend/README.md` | PR #24, PR #44 | OS-specific PowerShell setup, LAN HTTPS deployment procedure, Gate 4 HAProxy env wiring, and test commands. |

### B.3 Operational Commands & Verification Procedures (Windows 1 PowerShell)

```powershell
# 1. Build offline storefront artifact handed off by Ralph
.\.venv\Scripts\python.exe -B frontend\build.py

# 2. Launch FastAPI over LAN HTTPS (:8443) with Gate 4 HAProxy read/write routing
#    (.env sets STOREFRONT_ORIGIN=https://192.168.1.36:8443,
#     WRITE_DATABASE_URL=postgresql+psycopg://coffee_app:...@192.168.1.105:5433/coffee_db,
#     READ_DATABASE_URL=postgresql+psycopg://coffee_readonly:...@192.168.1.105:5434/coffee_db)
.\.venv\Scripts\python.exe -B -m uvicorn backend.main:app `
    --env-file .env --host 192.168.1.36 --port 8443 `
    --ssl-keyfile certs\lan-key.pem --ssl-certfile certs\lan-cert.pem

# 3. Verify liveness, dual-pool readiness, and 120-item catalog count
curl.exe -k -i https://192.168.1.36:8443/health
curl.exe -k -i https://192.168.1.36:8443/api/v1/health
(Invoke-RestMethod -SkipCertificateCheck https://192.168.1.36:8443/api/v1/catalog).products.Count

# 4. Run full automated backend & storefront contract regression tests
.\.venv\Scripts\python.exe -B -m unittest backend.test_api -v
.\.venv\Scripts\python.exe -B -m unittest discover -s frontend\tests -v
```

### B.4 Specific Engineering Problems Solved & Edge Cases Handled

1. **Idempotent Retry Race Condition (`pg_advisory_xact_lock` + `ON CONFLICT DO NOTHING`):** If a customer clicks "Place Order" twice rapidly or retries after a transient Wi-Fi drop, two concurrent transactions could check `pickup_orders` simultaneously and both attempt to deduct stock. I serialized retries sharing the same `order_id` UUID using `pg_advisory_xact_lock(hashtextextended(CAST(:order_id AS text), 0))` before reading `pickup_orders`, backed by a PostgreSQL unique PK backstop (`ON CONFLICT DO NOTHING`) and SHA-256 `request_hash` payload comparison.
2. **Stale Cookie Demotion Hazard on Checkout:** If an authenticated user's session expired before submitting checkout, silently falling back to guest checkout would misattribute an intended account order (`user_id = NULL`). In `create_order()`, whenever `SESSION_COOKIE` is present in cookies but invalid/expired in `user_sessions`, FastAPI immediately returns HTTP `401` and clears the cookie so the storefront prompts re-authentication cleanly.
3. **Preventing Password Leakage in Validation Errors:** FastAPI's default `RequestValidationError` handler echoes raw `input` fields, which can accidentally reflect plaintext passwords into logs or responses. My custom handler in `backend/main.py` strips raw input and emits strictly `("loc", "msg", "type")`, while SQLAlchemy sets `hide_parameters=True`.
4. **Surviving Live Replica Failover Without Crashing (`pool_pre_ping=True`):** During Rei's live Replica B outage, pooled sockets previously opened to `192.168.1.104` die immediately. Configuring `pool_pre_ping=True`, `connect_timeout=5`, and typed `DBAPIError` / `OperationalError` / `PoolTimeoutError` handlers returning clean HTTP `503` ensured FastAPI automatically recycled broken connections onto Replica A without requiring a process restart.
5. **Preventing Read-After-Write Anomalies in Gate 4 Routing:** In PR #44, I intentionally routed only `GET /api/v1/catalog` to `read_engine` (`:5434`, `default_transaction_read_only=on`), keeping login, checkout, immediate receipt retrieval, and `/api/v1/me/orders` on `engine` (`:5433` Primary). This eliminates stale-receipt reads caused by asynchronous replication lag and respects the exclusion of `user_sessions` from `coffee_pub`.

### B.5 Five Core DBMS Concepts Mastered Through This Role

1. **ACID Atomicity & Multi-Table Rollback:** Grouping header insertion (`pickup_orders`), inventory deduction (`branch_stock`), and line snapshots (`order_items`) inside one database transaction guarantees that a stock shortage (`409`) or lock timeout (`503`) rolls back every partial write cleanly.
2. **Pessimistic Row-Level Locking & Deadlock Prevention:** Understanding how PostgreSQL `SELECT ... FOR UPDATE` acquires row-level exclusive locks under MVCC, and why enforcing a deterministic `ORDER BY product_slug` acquisition sequence prevents circular wait deadlocks under concurrent checkouts.
3. **Keyset (Seek) Pagination vs. `OFFSET`:** Implementing `GET /api/v1/me/orders` with composite tuple comparison `(created_at, order_id) < (:cursor_created, :cursor_id)` enables PostgreSQL to jump directly into `idx_pickup_orders_user_created_id` in `0.172 ms` without scanning and discarding skipped rows.
4. **Layer-4 Proxy Pooling & Read/Write Separation:** Understanding that HAProxy balances TCP connections at socket creation time rather than per query, why application-level dual pools are required, and how `default_transaction_read_only=on` enforces read safety at the PostgreSQL session boundary.
5. **Single-Clock Database Consistency & Idempotency:** Relying on Primary PostgreSQL's `transaction_timestamp()` (`pickup_order_timestamps`) rather than client host clocks prevents LAN clock skew from violating `CHECK (pickup_at >= created_at)`, while cryptographic `request_hash` digests make network retries mathematically safe.

# Individual Technical Documentation — Michell

## Primary PostgreSQL 18 Administration, Option B Schema, Migrations, Roles & Replication Publisher

| Field | Specification |
| --- | --- |
| **Team Member** | Michell |
| **Assigned Hardware Node** | Windows 3 (`192.168.1.38`, Subnet `192.168.1.0/24`, Gateway `192.168.1.1`) |
| **Bound Database Service** | Primary PostgreSQL 18.7 (`192.168.1.38:5432`, Database `coffee_db`) |
| **Primary Responsibilities** | Option B 7-Table ERD & SQLAlchemy Models, Alembic Migrations `#1` & `#2`, 4 Least-Privilege Roles, 3.00M-Row Synthetic Bulk Loading, WAL Logical Publication `coffee_pub` |
| **Merged Pull Requests** | PR #11, PR #25, PR #38 |
| **Project Title** | Distributed Coffee Shop & Bakehouse DBMS (`kro.`) |
| **Date** | December 19, 2026 |

---

## Part A — Whole-System Distributed DBMS Mastery

### A.1 Six-Laptop Offline Distributed Topology

The `kro.` coffee shop and bakehouse DBMS runs strictly on six local laptops connected over an offline PLDT FiberHome HG6245D LAN (`192.168.1.0/24`, mask `255.255.255.0`, gateway `192.168.1.1`) without cloud databases or external internet access. My node, Windows 3 (`192.168.1.38`), hosts the authoritative Primary PostgreSQL 18.7 instance (`:5432`). Ralph's Chromebook (`192.168.1.106`) drives storefront and Locust HTTP requests to Menard's Windows 1 HTTPS FastAPI server (`https://192.168.1.36:8443`). Menard connects through Diane's HAProxy Layer-4 TCP proxy on MacBook M2 (`192.168.1.105`), which forwards all write and critical-read connections (`:5433`) to my Primary node and round-robin balances catalog read connections (`:5434`) across Diane's Replica A (`192.168.1.105:5432`) and Rei's Replica B (`192.168.1.104:5432`). JC (`192.168.1.102`, Windows 2) runs SQL benchmarks against my Primary and polls all three PostgreSQL nodes plus HAProxy `:8404/stats;csv` via the standalone monitoring dashboard (`http://192.168.1.102:8050`).

### A.2 Option B Seven-Table Relational Schema & Controlled Denormalization

In response to faculty guidance against unnecessary 2NF–5NF over-normalization, the team streamlined an initial ten-table schema into **Option B: seven relational tables**. Six domain tables (`users`, `branches`, `products`, `branch_stock`, `pickup_orders`, `order_items`) replicate via WAL logical replication, while `user_sessions` stays strictly **Primary-only**. Dropping five separate category and option tables in favor of PostgreSQL `JSONB` (`products.options_json` and `order_items.selected_options`) eliminated four-way joins on every catalog browse and receipt fetch. All currency columns use exact integer centavos (`price_cents`, `unit_price_cents`, `total_cents`), receipt items preserve purchase-time snapshots (`product_name`, `unit_price_cents`, `selected_options`), domain foreign keys enforce `ON DELETE RESTRICT` (`ON DELETE CASCADE` only on `user_sessions`), and zero PostgreSQL sequences are used.

### A.3 ACID Transactions, Locking & Multi-Layer Security

Every checkout on Windows 1 executes inside a single PostgreSQL transaction on my Primary node using `SET LOCAL lock_timeout = '2s'`, `pg_advisory_xact_lock`, SHA-256 `request_hash` retry verification, server-side pricing (`extra="forbid"`), and sorted row locking (`SELECT ... FROM branch_stock WHERE branch_code = :branch AND product_slug IN (:slugs) ORDER BY product_slug FOR UPDATE`) to eliminate overselling and deadlocks. Four least-privilege PostgreSQL roles (`coffee_app`, `coffee_readonly`, `jc_monitor`, `replicator`) isolate application writes, replica reads, read-only observability, and WAL replication, paired with Argon2id password hashes, `HttpOnly` SHA-256 cookies, zero-PII guest receipt tokens, and LAN HTTPS + `STOREFRONT_ORIGIN` enforcement.

### A.4 Gate 3 Bulk Data Scale & Verified Optimization Evidence

Executing Ralph's streaming `COPY ... FROM STDIN` loader (`--stage 1m`) locally on Windows 3 populated **3,000,556 core rows** (`1,000,005` `pickup_orders`, `1,950,066` `order_items`, `50,002` `users`, `120` `products`, `360` `branch_stock`, `3` `branches`) with `0` violations across all six `verify_integrity.sql` checks. JC's `compare --strict` (`Warnings: 0 (STRICT PASS)`, Server `192.168.1.38/32`) verified the exact impact of upgrading from `20261207_0001` to Migration `#2` (`20261218_0002`):

| Scenario | Plan Shift (Before -> After) | SQL Exec (Before -> After) | Speedup | 8 KB Buffers (Before -> After) |
| --- | --- | --- | ---: | --- |
| **1a — User Orders Page 1** | `Parallel Seq Scan` -> `Index Scan` | `69.874` -> `0.052 ms` | **1,343× SQL** (`14.71×` RTT) | `23,828` -> `28` |
| **1b — User Orders Page 2** | `Parallel Seq Scan` -> `Index Scan` | `92.417` -> `0.172 ms` | **537× SQL** (`19.69×` RTT) | `23,831` -> `29` |
| **2 — Branch 30d Recent** | `Parallel Seq Scan` -> `Index Scan` | `131.723` -> `0.079 ms` | **1,667× SQL** (`21.07×` RTT) | `23,817` -> `55` |
| **3 — Branch 30d Revenue** | `Parallel Seq Scan` -> `Parallel Seq Scan` | `307.352` -> `319.026 ms` | **0.98×** (selectivity limit) | `61,924` -> `61,956` |
| **4 — Product Analytics** | `Parallel Seq Scan` -> `Bitmap Index Scan` | `243.898` -> `219.140 ms` | **1.06×** (-38.4% buffers) | `61,905` -> `38,139` |
| **5 — Branch Stock Control** | `Seq Scan` -> `Seq Scan` | `0.099` -> `0.101 ms` | Control (360 rows) | `14` -> `14` |

Simultaneously, Ralph's 150-user Locust HTTPS test (`-u 150 -r 15 --tags history --reset-stats -t 60s`) improved `GET /api/v1/me/orders (page 1)` median latency from **`5,300 -> 2,300 ms` (2.3×)**, p95 from **`6,000 -> 3,200 ms`**, max from **`7,481 -> 3,600 ms`**, and page-1 throughput from **`685 -> 1,476` requests** (`1,373 -> 2,950` total, `~61.5 req/s`, `0` errors), shifting the remaining bottleneck cleanly to single-worker Uvicorn/TLS queueing.

### A.5 Gate 4–5 Logical Replication, Failover & Disaster Recovery

With `wal_level = logical` and bounded `max_slot_wal_keep_size` on Windows 3, `PUBLICATION coffee_pub` streams the 6 core tables to `sub_replica_a` (Diane) and `sub_replica_b` (Rei) at `0 B` lag. HAProxy splits `:5433` writes and `:5434` reads (`50/50` verified via `verify_read_split.sh`) using L4 TCP probes (`check inter 2s fall 2 rise 2`) under strict `scram-sha-256`. During Rei's live Replica B outage (`50/50 -> 100/0 -> 50/50`), my Primary's replication slot safely retained uncommitted WAL until `Start-Service` replayed back to `0 B` lag, while 6 transient `503`s in the ~4s window cleared via `pool_pre_ping=True`. Rei's `coffee_db_backup_restore.ps1` verified `pg_dump -Fc` / `pg_restore -j 4` recovery via full column-hash fingerprinting and `0` integrity violations.

---

## Part B — Individual Role, Ownership, Deliverables & Technical Walkthrough

### B.1 Hardware Node, Network Allocation & Primary DB Administration Scope

On **Windows 3 (`192.168.1.38`)**, I administrate the Primary PostgreSQL 18.7 server (`coffee_db`), author the team's reviewed SQLAlchemy schema models and Alembic migrations (`schema/`), maintain the four least-privilege database roles, execute the 1M-row bulk data loads (using Windows 3's ample SSD capacity rather than overloading Ralph's Chromebook or JC's Windows 2), and manage the Gate 4 logical publication (`coffee_pub`) and `pg_stat_statements` instrumentation.

### B.2 Owned Files & Engineering Deliverables

| Path | Merged PR | Functional Responsibility |
| --- | --- | --- |
| `site-docs/erd.md`, `data-mapping.md`, `migration-plan.md` | PR #11 | Approved Gate 1 Option B ERD, table/column rationale, controlled denormalization analysis, and forward/rollback migration procedure. |
| `schema/models.py` | PR #11, PR #38 | SQLAlchemy 2.x ORM definitions for all 7 tables, deterministic `NAMING_CONVENTION`, explicit `CHECK`/`UNIQUE`/`FK` constraints, `pickup_order_timestamps()`, and declared Gate 3 indexes. |
| `schema/migrations/versions/20261207_0001_initial_pickup_schema.py` | PR #11 | Baseline Gate 1–2 Option B migration (PKs and `UNIQUE` constraints only, intentionally deferring secondary indexes so Gate 3 baselines show genuine sequential scans). |
| `schema/migrations/versions/20261218_0002_gate3_indexes.py` | PR #38 | Gate 3 optimization migration adding `idx_pickup_orders_branch_created`, partial `idx_pickup_orders_user_created_id`, and `idx_order_items_product_slug`, guarded by `lock_timeout = '5s'`, catalog `pg_get_indexdef` + `indisvalid`/`indisready` validation, and `ANALYZE`. |
| `schema/scripts/setup_roles.sql` & `verify_roles.sql` | PR #25 | Idempotent primary/replica 4-role provisioning (`coffee_app`, `coffee_readonly`, `jc_monitor`, `replicator`) with zero passwords in SQL/argv, verified by 26 Primary / 15 Replica automated privilege tests. |
| `schema/scripts/verify_constraints.sql` & `verify_integrity.sql` | PR #11 | 11 negative constraint tests + 1 ASAP single-clock test, plus 6 read-only relational/JSONB/password-hash integrity checks (`violations = 0`). |
| `schema/fixtures/sample_pickup_seed.sql` & `schema/README.md` | PR #11, PR #25, PR #38 | Deterministic demo fixture (`ana.demo@example.com`, 3 locked branches) and complete PowerShell migration/role runbook. |

### B.3 Operational Commands & Verification Procedures (Windows 3 PowerShell)

```powershell
# 1. Configure session-scoped PG* vars (UTF-8 for accented pastry names, masked password)
$env:PGHOST = "localhost"; $env:PGPORT = "5432"; $env:PGUSER = "postgres"
$env:PGDATABASE = "coffee_db"; $env:PGCLIENTENCODING = "UTF8"

# 2. Gate 3 Baseline -> Seed -> 1M COPY Load -> Integrity Audit
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini upgrade 20261207_0001
psql -v ON_ERROR_STOP=1 -f schema\fixtures\sample_pickup_seed.sql
.\schema\.venv\Scripts\python.exe scripts\data\seed_catalog.py --catalog 120
.\schema\.venv\Scripts\python.exe scripts\data\generate_synthetic_orders.py --stage 1m
psql -v ON_ERROR_STOP=1 -f schema\scripts\verify_integrity.sql

# 3. Apply Gate 3 Index Migration #2 (after JC & Ralph finish unindexed Act 2 baselines)
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini upgrade head

# 4. Provision & audit 4 least-privilege roles in Primary mode (passwords set privately via \password)
psql -v ON_ERROR_STOP=1 -v node=primary -f schema\scripts\setup_roles.sql
psql -v ON_ERROR_STOP=1 -v node=primary -f schema\scripts\verify_roles.sql

# 5. Create Gate 4 explicit 6-table logical publication (excludes user_sessions & alembic_version)
psql -v ON_ERROR_STOP=1 -c "CREATE PUBLICATION coffee_pub FOR TABLE users, branches, products, branch_stock, pickup_orders, order_items;"
psql -v ON_ERROR_STOP=1 -f infra\replication\replica-b\verify_primary_side.sql
```

### B.4 Specific Engineering Problems Solved & Edge Cases Handled

1. **Eliminating LAN Clock-Skew Failures on ASAP Orders (`pickup_order_timestamps`):** During Gate 1 review, we recognized that `CHECK (pickup_at >= created_at)` could reject valid ASAP orders if Windows 1 Python generated `pickup_at` milliseconds behind Windows 3 PostgreSQL's `DEFAULT now()`. I implemented `schema.models.pickup_order_timestamps(slot_minutes)` using `func.now()` and `make_interval(mins => :slot_minutes)` so both timestamps derive atomically from Primary PostgreSQL's single `transaction_timestamp()`.
2. **Primary vs. Replica Least-Privilege Separation (`-v node=primary|replica`):** Logical subscribers must never grant `coffee_app` write permissions or `replicator` login privileges. Following PR #25 review, I refactored `setup_roles.sql` with psql conditional `\if :_is_primary` blocks and column-level grants (`UPDATE (quantity)` on `branch_stock`, restricted column lists on `users` omitting `password_hash` and `email` where unauthorized), verified by `verify_roles.sql`.
3. **Hardening Gate 3 Index Migration (`pg_get_indexdef` + `indisvalid` + `lock_timeout`):** In PR #38, using bare `CREATE INDEX IF NOT EXISTS` risked silently passing if a stale or invalid index already occupied the same name. I added `SET LOCAL lock_timeout = '5s'` and a `DO $$` catalog verification block resolving schema dynamically via `regclass` and asserting exact `pg_get_indexdef()` equality plus `indisvalid AND indisready`, rolling back immediately on any mismatch.
4. **Preventing Primary Disk Exhaustion Under Replica Outage:** Configuring `wal_level = logical` alongside a finite `max_slot_wal_keep_size` in `postgresql.conf` ensures that if a replica disconnects indefinitely, Primary retains bounded WAL rather than filling the Windows 3 system volume.
5. **Windows PowerShell UTF-8 Encoding for Catalog Fixtures:** Windows `psql` defaults to `WIN1252`, corrupting accented product names such as `Ube Cream Frappé`. Documenting `$env:PGCLIENTENCODING = "UTF8"` in `schema/README.md` eliminated encoding drift across Windows nodes.

### B.5 Five Core DBMS Concepts Mastered Through This Role

1. **Controlled Denormalization & Pragmatic Normalization:** Weighing 3NF/5NF purity against OLTP join overhead by retaining strict relational keys and constraints for core entities while leveraging PostgreSQL `JSONB` for variable product options and immutable receipt snapshots.
2. **Composite & Partial B-Tree Index Design:** Ordering index columns by equality predicate first, then range/sort direction (`(user_id, created_at DESC, order_id DESC)`), and applying `WHERE (user_id IS NOT NULL)` to shrink index size and reduce write amplification on guest orders.
3. **Database-Enforced Integrity & Constraint Hierarchy:** Using `CHECK`, `UNIQUE`, `PRIMARY KEY`, and `ON DELETE RESTRICT` constraints inside PostgreSQL so data invariants hold regardless of which client, script, or API version writes to `coffee_db`.
4. **Principle of Least Privilege & Column-Level RBAC:** Revoking default `PUBLIC` privileges and granting granular table and column permissions (`SELECT (user_id, is_synthetic, created_at)` for `jc_monitor`, `UPDATE (quantity)` for `coffee_app`) to prevent privilege escalation and PII exposure.
5. **Logical Replication Publisher Internals:** Managing `wal_level = logical`, explicit table-scoped publications, replication slots, `ANALYZE` statistics refreshes, and manual DDL coordination across independent Alembic migration histories on Primary and subscribers.

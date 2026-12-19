# Individual Technical Documentation — Rei

## PostgreSQL 18 Replica B, Atomic Backup & Disaster Recovery, Live Failover & Cross-PR QA

| Field | Specification |
| --- | --- |
| **Team Member** | Rei |
| **Assigned Hardware Node** | Windows 4 (`192.168.1.104`, Subnet `192.168.1.0/24`, Gateway `192.168.1.1`) |
| **Bound Database Service** | PostgreSQL 18.7 Logical Replica B (`192.168.1.104:5432`, Subscription `sub_replica_b`) |
| **Primary Responsibilities** | Gate 4 Replica B Provisioning & Verification, Gate 3 & Gate 5 Atomic Backup/Restore & Hash-Fingerprint Verification, Live Failover Execution, Cross-PR Live PG 18 QA Auditing |
| **Merged Pull Requests** | PR #10, PR #42, PR #43, PR #45 (plus cross-PR live PG 18 verification audits on PR #11, #14, #25, #36, #40, #46) |
| **Project Title** | Distributed Coffee Shop & Bakehouse DBMS (`kro.`) |
| **Date** | December 19, 2026 |

---

## Part A — Whole-System Distributed DBMS Mastery

### A.1 Six-Laptop Offline Distributed Architecture

The `kro.` coffee shop and bakehouse DBMS runs completely locally on six laptops joined over an offline PLDT FiberHome HG6245D wireless LAN (`192.168.1.0/24`, mask `255.255.255.0`, gateway `192.168.1.1`) with zero cloud databases and zero internet dependency. Ralph's Chromebook (`192.168.1.106`) executes storefront browsing and Locust HTTP load tests against Menard's Windows 1 HTTPS application tier (`https://192.168.1.36:8443`). Menard routes write and critical-read SQLAlchemy pools to Diane's MacBook M2 HAProxy write listener (`192.168.1.105:5433` -> Michell's Primary PostgreSQL 18.7 on Windows 3 at `192.168.1.38:5432`) and read-only catalog traffic to Diane's HAProxy read listener (`192.168.1.105:5434`), which balances new TCP connections across Diane's Replica A (`192.168.1.105:5432`) and my Replica B on Windows 4 (`192.168.1.104:5432`). JC (`192.168.1.102`, Windows 2) coordinates benchmarks and monitors all three PostgreSQL nodes plus HAProxy's `:8404/stats;csv` feed through the live operations dashboard (`http://192.168.1.102:8050`).

### A.2 Option B Seven-Table Relational Schema & Controlled Denormalization

Following professor guidance against over-normalizing drink options into five unnecessary lookup tables, the team locked **Option B: seven relational tables** (`users`, `user_sessions`, `branches`, `products`, `branch_stock`, `pickup_orders`, and `order_items`). Six domain tables publish through `coffee_pub`, while `user_sessions` stays strictly **Primary-only**. Three fixed branches (`'sta-mesa'`, `'valenzuela'`, `'quezon-city'`) and 120 menu items form 360 rows in `branch_stock`. `products.options_json` (`JSONB`) encodes allowed customizations and integer centavo surcharges, while `order_items` snapshots `product_name`, `unit_price_cents`, and `selected_options` (`JSONB`) immutably at purchase time. All monetary values use integer centavos, domain foreign keys enforce `ON DELETE RESTRICT` (`ON DELETE CASCADE` applies only to `user_sessions`), and all primary keys use UUIDs or natural/composite keys with zero PostgreSQL sequences so logical replication never suffers sequence drift.

### A.3 ACID Transactions, Row Locking & Security Boundaries

Menard's checkout endpoint executes inside one ACID transaction guarded by `SET LOCAL lock_timeout = '2s'`, per-UUID `pg_advisory_xact_lock`, SHA-256 `request_hash` idempotency, server-side pricing (`extra="forbid"`), and deterministic `SELECT ... FROM branch_stock ... ORDER BY product_slug FOR UPDATE` locking to eliminate overselling and circular deadlocks. Michell's four least-privilege roles (`coffee_app`, `coffee_readonly`, `jc_monitor`, `replicator`) strictly segregate write, read-replica, monitoring, and replication access (with `coffee_app` and `replicator` revoked entirely on replica nodes). Passwords are hashed with Argon2id, login sessions use `HttpOnly` SHA-256 cookies, guest receipts use zero-PII `X-Guest-Receipt-Token` headers, and LAN transport enforces HTTPS plus `STOREFRONT_ORIGIN`.

### A.4 Gate 3 Scale, Indexing & Verified Performance Gains

Using Ralph's streaming `COPY ... FROM STDIN` loader (`--stage 1m`), Michell populated **3,000,556 core rows** (`1,000,005` `pickup_orders`, `1,950,066` `order_items`, `50,002` `users`, `120` `products`, `360` `branch_stock`, `3` `branches`, `0` violations across all six `verify_integrity.sql` checks). Upgrading from unindexed `20261207_0001` to Migration `#2` (`20261218_0002` — creating `idx_pickup_orders_branch_created`, partial `idx_pickup_orders_user_created_id`, and `idx_order_items_product_slug` plus `ANALYZE`) delivered verified improvements validated under JC's `compare --strict` (`Warnings: 0 (STRICT PASS)`, Server `192.168.1.38/32`):

| Workload | Before (`20261207_0001`) | After (`20261218_0002`) | Verified Result & Architectural Meaning |
| --- | --- | --- | --- |
| **SQL 1a — User Orders Page 1** | `69.874 ms` (`23,828` pages) | `0.052 ms` (`28` pages) | **1,343× SQL** (`14.71×` RTT `83.60 -> 5.68 ms`), `Parallel Seq Scan -> Index Scan`. |
| **SQL 1b — User Orders Page 2** | `92.417 ms` (`23,831` pages) | `0.172 ms` (`29` pages) | **537× SQL** (`19.69×` RTT `100.29 -> 5.09 ms`), composite keyset cursor `Index Scan`. |
| **SQL 2 — Branch 30d Recent** | `131.723 ms` (`23,817` pages) | `0.079 ms` (`55` pages) | **1,667× SQL** (`21.07×` RTT `136.48 -> 6.48 ms`), top-50 branch queue `Index Scan`. |
| **SQL 3 — Branch 30d Revenue** | `307.352 ms` (`61,924` pages) | `319.026 ms` (`61,956` pages) | `0.98×` — honest low-selectivity tradeoff where Seq Scan + Hash Join remains optimal. |
| **SQL 4 — Product Analytics** | `243.898 ms` (`61,905` pages) | `219.140 ms` (`38,139` pages) | `1.06×` via `Bitmap Index Scan`, reducing 8 KB buffer reads by 38.4%. |
| **SQL 5 — Branch Stock Control** | `0.099 ms` (`14` pages) | `0.101 ms` (`14` pages) | `Seq Scan -> Seq Scan` control on 360-row table. |
| **Locust 150-User HTTP (Page 1)** | Median `5,300 ms`, p95 `6,000 ms`, `685` reqs | Median `2,300 ms`, p95 `3,200 ms`, `1,476` reqs | **2.3× median speedup**, max `7,481 -> 3,600 ms`, `1,373 -> 2,950` total (`~61.5 req/s`, `0` errors); remaining queue shifted to single Uvicorn/TLS worker. |

### A.5 Gate 4–5 Replication, HAProxy Split, Live Failover & Recovery

Primary streams the 6 published tables (`coffee_pub`) to `sub_replica_a` and `sub_replica_b` at `0 B` lag, with DDL applied independently via Alembic on each subscriber. Diane's HAProxy balances `:5434` unpooled read TCP connections at an exact 50/50 alternating ratio (`verify_read_split.sh`) using L4 TCP health checks (`check inter 2s fall 2 rise 2`) under strict `scram-sha-256`. Stopping my Replica B service verified live failover (`50/50 -> 100/0 -> 50/50`) with 6 honest transient `503`s in the ~4s window handled cleanly by `pool_pre_ping=True`, followed by zero-loss WAL catch-up to `0 B` lag upon restart. My backup harness separately proves point-in-time disaster recovery beyond replication.

---

## Part B — Individual Role, Ownership, Deliverables & Technical Walkthrough

### B.1 Hardware Node, Network Allocation & Reliability / QA Scope

On **Windows 4 (`192.168.1.104`)**, I own **PostgreSQL 18 Replica B (`sub_replica_b`)**, the **atomic backup, parallel restore, and row-hash fingerprint verification pipeline** (`infra/backup/`), **live failover testing**, and **cross-PR live PostgreSQL 18 QA auditing**. Because Windows 4 hosts an independent PostgreSQL 18.7 instance, I routinely verified teammates' migrations, role scripts, monitoring resilience, benchmark comparators, and HAProxy templates against live databases before merge.

### B.2 Owned Files & Engineering Deliverables

| Path | Merged PR | Functional Responsibility |
| --- | --- | --- |
| `infra/replication/replica-b/setup_replica_b.ps1` | PR #42, PR #45 | Idempotent Windows PowerShell provisioning script that migrates empty `coffee_db` to `20261218_0002`, applies replica-mode roles (`setup_roles.sql -v node=replica`), creates `SUBSCRIPTION sub_replica_b`, waits for initial table sync, and runs verification. |
| `infra/replication/replica-b/verify_replica_b.sql` | PR #42, PR #45 | Read-only 6-check subscriber audit (`PASS`/`FAIL` for Alembic revision, `sub_replica_b` worker state, 6-table sync status, replica-only role restrictions, row counts, and non-negative lag). |
| `infra/replication/replica-b/verify_primary_side.sql` | PR #42, PR #45 | Read-only 4-check publisher audit run on Windows 3 confirming `wal_level = logical`, finite `max_slot_wal_keep_size`, exact 6-table `coffee_pub` membership, and `streaming` slot lag. |
| `infra/backup/coffee_db_backup_restore.ps1` | PR #43, PR #45 | Automated backup/restore verifier: captures pre-dump fingerprint, runs compressed `pg_dump -Fc`, creates a `TEMPLATE template0` scratch DB (`coffee_db_restore_*`), runs parallel `pg_restore -j 4`, compares post-restore fingerprint, and runs `verify_integrity.sql`. |
| `infra/backup/coffee_db_fingerprint.sql` | PR #43 | Deterministic SQL audit computing Alembic revision, constraint/index inventory, per-table row counts, and column-level row-hash fingerprints across every table so verification never relies on exit code `0` alone. |
| `infra/backup/COFFEE_DB_BACKUP_RUNBOOK.md` & `REPLICA_B_PLAN.md` | PR #10, PR #43 | Complete backup/restore manual commands, safety rules, flag rationales, and Replica B runbook. |
| `infra/backup/verify_backup_restore.ps1` & `practice_seed.sql` | PR #10 | Gate 1 isolated backup/restore practice harness (`rei_backup_practice_*`) preserving clean separation from production `coffee_db`. |

### B.3 Operational Commands & Verification Procedures (Windows 4 PowerShell)

```powershell
# 1. Dry-run and provision PostgreSQL 18 Replica B (sub_replica_b -> Michell 192.168.1.38)
.\infra\replication\replica-b\setup_replica_b.ps1 -PrimaryHost 192.168.1.38 -DryRun
.\infra\replication\replica-b\setup_replica_b.ps1 -PrimaryHost 192.168.1.38

# 2. Verify Replica B health, role lockdown, and 3.00M synchronized rows
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -U postgres -h 127.0.0.1 -d coffee_db `
    -v ON_ERROR_STOP=1 -f infra\replication\replica-b\verify_replica_b.sql

# 3. Run atomic compressed backup, parallel restore (-j 4), fingerprint diff, and integrity check
.\infra\backup\coffee_db_backup_restore.ps1 -Jobs 4 -KeepRestore

# 4. Execute live Gate 5 Failover Test (50/50 -> 100/0 -> 50/50)
Stop-Service postgresql-x64-18          # HAProxy ejects replica_b in ~4s; Diane serves 100% reads
# ... observe JC Dashboard (:8050) & Primary WAL slot buffering ...
Start-Service postgresql-x64-18         # sub_replica_b replays WAL to 0 B lag; 50/50 restored
```

### B.4 Specific Engineering Problems Solved & Edge Cases Handled

1. **Proving Restore Fidelity Beyond Exit Code `0` (`coffee_db_fingerprint.sql`):** A `pg_restore` command returning exit code `0` does not by itself prove that every column, index, constraint, and centavo sum survived intact. I wrote `coffee_db_fingerprint.sql` to compare full schema metadata and row-level column hashes before dump and after parallel restore alongside `verify_integrity.sql` (`0` violations across 3.00M rows).
2. **Preventing Accidental Replication Loops on Restore (`--no-publications --no-subscriptions`):** Taking a `pg_dump` as `postgres` from a live subscriber embeds its `CREATE SUBSCRIPTION` definition inside the archive. Passing `--no-owner --no-privileges --no-publications --no-subscriptions` into `pg_restore` against a `TEMPLATE template0` scratch database guarantees a restored verification copy can never accidentally start subscribing or colliding with production slots.
3. **Hardening PowerShell 5.1 Native `stderr` & Environment Precedence (PR #45):** Windows PowerShell 5.1 treats informational `stderr` notices from `psql`/`alembic` as terminating errors under `$ErrorActionPreference = "Stop"`, and inherited `DATABASE_URL` variables could override `MIGRATION_DATABASE_URL` during setup. I hardened `setup_replica_b.ps1` and `coffee_db_backup_restore.ps1` for strict PS 5.1 safety, explicit env precedence, `NULL` lag handling when a worker is initializing, and scratch-DB naming guards refusing to drop any database not matching `coffee_db_restore_*`.
4. **Preventing Dump Secret Leakage:** Because `pg_dump -Fc` exports `users.password_hash` and `user_sessions.token_hash`, I configured `infra/backup/.gitignore` to block `*.dump` and report artifacts from ever entering Git and documented post-defense local dump cleanup.
5. **Cross-PR Live PostgreSQL 18 QA Auditing:** Throughout Gates 1–4, I executed independent live PostgreSQL 18 verifications across teammates' PRs — catching Alembic revision pinning gaps (Issue #36), monitoring collector timeout/keepalive edge cases (PR #40), `scram-sha-256` L4 check timing (PR #46), and replica-mode role boundaries (PR #25).

### B.5 Five Core DBMS Concepts Mastered Through This Role

1. **Why Replicas Are Not Backups:** Logical replication streams `DELETE` and `DROP` operations to all subscribers in milliseconds; only an immutable point-in-time archive (`pg_dump -Fc`) protects against human error or data corruption.
2. **Repeatable-Read Consistent Snapshots (`pg_dump`):** Understanding how `pg_dump` uses PostgreSQL MVCC to export a transactionally consistent snapshot of all tables at one exact instant even while live orders are being committed, and why comparing source vs. restore fingerprints requires quiesced writes.
3. **Compressed Custom Archive (`-Fc`) vs. Parallel Restore (`-j 4`):** Understanding why `-Fc` archives are much smaller than on-disk databases (storing compressed heap data plus `CREATE INDEX` DDL rather than raw B-Tree pages) and why `-j 4` cannot combine with `--single-transaction`, making `--exit-on-error` into an isolated `template0` scratch DB the safe atomic pattern.
4. **WAL Replication Slot Buffering & Zero-Loss Failover Recovery:** Observing firsthand how Primary retains WAL records inside `sub_replica_b`'s logical replication slot during `Stop-Service` (bounded by `max_slot_wal_keep_size`) and automatically replays every missed order back to `0 B` lag upon `Start-Service`.
5. **Logical Subscriber Lifecycle & DDL Independence:** Recognizing why `sub_replica_b` requires an empty pre-migrated schema (`20261218_0002`), replica-mode read-only role grants (`setup_roles.sql -v node=replica`), and separate Alembic tracking (`alembic_version` excluded from `coffee_pub`).

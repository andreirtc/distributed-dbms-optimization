# Schema & Alembic Migrations — Option B (`Windows 3 — Michell`)

> **Status:** **Gate 1–2 Locked (`20261207_0001` + Least-Privilege Roles) · Gate 3 Indexes Added (`20261218_0002`, Issue #22 / Issue #36)**  
> **Owner:** Michell — **Windows 3 (Michell)** (Primary PostgreSQL 18 Administrator)  
> **Related Docs:** [Option B ERD & Normalization](../site-docs/erd.md) · [Data Mapping](../site-docs/data-mapping.md) · [Migration & Rollback Plan](../site-docs/migration-plan.md)

---

## 1. Directory Layout

```text
schema/
├── .gitignore                                       # Ignores local .venv/, __pycache__/, .env
├── README.md                                        # This guide
├── __init__.py
├── alembic.ini                                      # Alembic config (NO hardcoded passwords)
├── models.py                                        # SQLAlchemy 2.x ORM models (Option B — 7 tables + Gate 3 indexes)
├── requirements.txt                                 # SQLAlchemy 2.x, Alembic, psycopg[binary]
├── migrations/
│   ├── env.py                                       # Resolves MIGRATION_DATABASE_URL -> DATABASE_URL -> PG*; localhost guardrail
│   ├── script.py.mako
│   └── versions/
│       ├── 20261207_0001_initial_pickup_schema.py   # Gate 1-2 Option B 7-table schema (unindexed baseline)
│       └── 20261218_0002_gate3_indexes.py           # Gate 3 composite B-Tree indexes + ANALYZE
├── fixtures/
│   └── sample_pickup_seed.sql                       # Tiny deterministic Option B synthetic fixture
└── scripts/
    ├── setup_roles.sql                              # Idempotent primary/replica 4-role setup (zero passwords in SQL/argv)
    ├── verify_roles.sql                             # 26 primary / 15 replica least-privilege role verification tests
    ├── verify_integrity.sql                         # 6 read-only zero-violation integrity checks
    └── verify_constraints.sql                       # 11 negative constraint tests + 1 ASAP single-clock test
```

---

## 2. One-Time Virtual Environment Setup (Windows PowerShell)

Run from the repository root (`C:\Users\ASUS\Documents\DBMS`):

```powershell
python -m venv schema\.venv
.\schema\.venv\Scripts\python.exe -m pip install -r schema\requirements.txt
.\schema\.venv\Scripts\alembic.exe --version
```

> **Never commit `schema/.venv/` or `.env` files to Git.**

---

## 3. Offline SQL Review (No Database Connection Required)

Inspect the exact PostgreSQL 18 DDL that Alembic generates before touching any database:

```powershell
# Preview Option B CREATE TABLE / constraint DDL
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini upgrade head --sql

# Preview DROP TABLE rollback DDL
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini downgrade head:base --sql
```

---

## 4. Live PostgreSQL 18 Verification on a Fresh Local Database (Windows PowerShell)

### Step 1: Set local PostgreSQL environment variables for this PowerShell session only
Using `PG*` environment variables (with a masked password prompt) works for **both** Alembic and `psql`, never prints your password on screen, and safely handles special characters like `@`, `#`, or `%` without URL-encoding:

```powershell
Remove-Item Env:MIGRATION_DATABASE_URL, Env:DATABASE_URL -ErrorAction SilentlyContinue
$env:PGHOST = "localhost"
$env:PGPORT = "5432"
$env:PGUSER = "postgres"
$env:PGDATABASE = "coffee_db"
$env:PGCLIENTENCODING = "UTF8"
$secure = Read-Host -Prompt "Enter local postgres password" -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new("", $secure).Password
```

> **Windows UTF-8 tip:** Setting `$env:PGCLIENTENCODING = "UTF8"` ensures accented menu names in `sample_pickup_seed.sql` (such as `Ube Cream Frappé`) load cleanly on Windows PowerShell instead of defaulting to `WIN1252`.

*(Alternatively, set `$env:MIGRATION_DATABASE_URL` — preferred in Gate 2+ to keep Alembic's migration role separate from FastAPI's least-privilege `DATABASE_URL` app role — or `$env:DATABASE_URL`, URL-encoding `@` as `%40` if your password contains `@`.)*

### Step 2: Start from a fresh local `coffee_db` (especially if upgrading from the earlier 10-table draft)
```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS coffee_db WITH (FORCE);" -c "CREATE DATABASE coffee_db;"
```

### Step 3: Apply Option B Migrations (`20261207_0001` baseline vs. `20261218_0002` indexed `head`)
> **Gate 3 & Gate 4 Rules:**
> - **Act 2 unindexed baseline:** Migrate explicitly to **`20261207_0001`** (do **not** apply `20261218_0002` until Act 3!).
> - **Pause app writes briefly on large tables:** `20261218_0002` builds the 3 indexes inside Alembic's transaction (brief write lock on `pickup_orders` / `order_items`, ~2s at 500k orders, guarded by `SET LOCAL lock_timeout = '5s'`).
> - **Gate 4 logical replication:** Run `alembic upgrade head` on **Primary (Windows 3), Replica A (MacBook M2), and Replica B (Windows 4) separately** — PostgreSQL logical replication does **not** replicate DDL or indexes!

```powershell
# Unindexed Act 2 baseline (7 tables, PKs & UNIQUE constraints ONLY):
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini upgrade 20261207_0001

# Act 3 Optimization & Gate 4 Primary/Replica A/Replica B (adds the 3 Gate 3 B-Tree indexes + ANALYZE):
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini upgrade head
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini current
```
*Expected output at head:* `20261218_0002 (head)`  
*(To roll back ONLY the 3 Gate 3 indexes while preserving all table rows, run `.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini downgrade 20261207_0001`.)*

### Step 4: Load the tiny deterministic Option B synthetic fixture
```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -v ON_ERROR_STOP=1 -f schema\fixtures\sample_pickup_seed.sql
```
*Expected row counts (7 tables):* `branch_stock = 21`, `branches = 3`, `order_items = 5`, `pickup_orders = 3`, `products = 7`, `user_sessions = 1`, `users = 2`.  
*(Re-running the command returns `INSERT 0 0` across all 7 tables with identical counts.)*

### Step 5: Run the 6 read-only integrity checks (must all report `0` violations)
```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -v ON_ERROR_STOP=1 -f schema\scripts\verify_integrity.sql
```

### Step 6: Run the 12 constraint & ASAP single-clock tests
```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -v ON_ERROR_STOP=1 -f schema\scripts\verify_constraints.sql
```
*Expected output:* `PASS Test 1` through `PASS Test 12`, `ALL 12 CONSTRAINT & ASAP SINGLE-CLOCK TESTS PASSED.`, and `ROLLBACK`.

### Step 7: Verify clean rollback (`downgrade base`) and re-upgrade (`upgrade head`)
```powershell
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini downgrade base
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini upgrade head
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini current
```

### Step 8: Clear the password from your PowerShell session when finished
```powershell
Remove-Item Env:PGPASSWORD, Env:MIGRATION_DATABASE_URL, Env:DATABASE_URL -ErrorAction SilentlyContinue
```

---

## 5. Least-Privilege PostgreSQL 18 Roles (Gate 2 / Issue #22)

No application service, monitoring dashboard, or replication subscriber may connect as the `postgres` superuser. Run [`scripts/setup_roles.sql`](scripts/setup_roles.sql) **as a PostgreSQL superuser** (`postgres` on Windows/Linux, or the local Homebrew superuser on macOS) after `alembic upgrade head`:
- **Primary (`Windows 3 — Michell`):** run with `-v node=primary` *(the default)* to configure all 4 roles (`coffee_app`, `coffee_readonly`, `jc_monitor`, `replicator`).
- **Logical Replicas (`MacBook M2 — Diane`, `Windows 4 — Rei`, Gate 4):** run with **`-v node=replica`** so **only** `coffee_readonly` and `jc_monitor` get access — `coffee_app` and `replicator` are explicitly omitted/revoked on subscribers so a misrouted write URL can never write locally and break logical replication.
- **Optional dedicated Alembic login (`MIGRATION_DATABASE_URL`):** if Alembic connects as a separate non-owner role, pass **`-v migration_role=<your_migrator_role>`** so its `CONNECT` privilege on `coffee_db` is preserved after `REVOKE ALL ON DATABASE ... FROM PUBLIC` (the database owner always keeps `CONNECT` automatically).

### Role Privilege Matrix

| Role | Node(s) | Consumer | Role Attributes & Defaults | Allowed on `coffee_db` | Explicitly Blocked |
| --- | --- | --- | --- | --- | --- |
| **`coffee_app`** | **Primary only** | Menard FastAPI Write pool (`DATABASE_URL` / Gate 4 `:5433`) | `LOGIN`, no superuser/DDL/replication | `SELECT` on `branches, products`; `SELECT, UPDATE (quantity)` on `branch_stock`; `SELECT, INSERT` on `users, pickup_orders, order_items`; `SELECT, INSERT, DELETE` on `user_sessions` | DDL (`CREATE`/`DROP`/`ALTER`), `UPDATE` on `branch_stock` key columns, `DELETE` on `users`/`branch_stock`/`pickup_orders`/`order_items`, `UPDATE` on `products`/`pickup_orders`/`order_items` *(Option A append-only receipts)*, `alembic_version` |
| **`coffee_readonly`** | **Primary + Replicas** | Menard FastAPI Read-Replica pool (Gate 4 `:5434`) | `LOGIN`, `default_transaction_read_only = on` *(convenience default; enforced by zero write GRANTs)* | `SELECT` on `branches, products, branch_stock, pickup_orders, order_items` + public columns `(user_id, email, full_name, is_synthetic, created_at)` of `users` | All DML/DDL writes, `users.password_hash`, `user_sessions`, `alembic_version`, `pg_monitor` |
| **`jc_monitor`** | **Primary + Replicas** | JC Benchmarks & Monitoring Dashboard (Windows 2) | `LOGIN`, `default_transaction_read_only = on` *(convenience default; enforced by zero write GRANTs)*, member of `pg_monitor` | `SELECT` on `branches, products, branch_stock, pickup_orders, order_items, alembic_version` + `(user_id, is_synthetic, created_at)` of `users`; `pg_stat_*` / `pg_replication_slots` views | All DML/DDL writes, `users.password_hash`, `users.email`, `users.full_name`, `user_sessions` |
| **`replicator`** | **Primary only** | Diane (Replica A) & Rei (Replica B) logical subscriptions (Gate 4) | `LOGIN`, `REPLICATION` (NOT superuser) | `SELECT` on the **6 published domain tables** (`users, branches, products, branch_stock, pickup_orders, order_items`) for initial table-sync `COPY` | All DML/DDL writes, `user_sessions` (Primary-only), `alembic_version` (per-node DDL) |

> **Security note on `default_transaction_read_only`:** Any session can override `default_transaction_read_only` with `SET`. It is a helpful guardrail against accidental writes, while the **real security enforcement** is that `coffee_readonly` and `jc_monitor` hold **zero write `GRANT`s** (`SQLSTATE 42501 insufficient_privilege` even if a session runs `SET default_transaction_read_only = off`).
>
> *(In Gate 4, HAProxy's `option pgsql-check user ...` on MacBook M2 can use `coffee_readonly` or a dedicated non-superuser health-check role scoped strictly to HAProxy's LAN IP in `pg_hba.conf`.)*

### Step 1: Apply roles & grants (NO passwords in SQL or command-line arguments!)

Run as superuser (`postgres` on Windows) — connect using `PG*` env vars from Section 4 Step 1:

```powershell
$psql = "C:\Program Files\PostgreSQL\18\bin\psql.exe"

# On Primary (Windows 3 — default node=primary):
& $psql -v ON_ERROR_STOP=1 -v node=primary -f schema\scripts\setup_roles.sql
& $psql -v ON_ERROR_STOP=1 -v node=primary -f schema\scripts\verify_roles.sql

# On Replicas (MacBook M2 / Windows 4 in Gate 4 — skips & revokes coffee_app + replicator):
# & $psql -v ON_ERROR_STOP=1 -v node=replica -f schema\scripts\setup_roles.sql
# & $psql -v ON_ERROR_STOP=1 -v node=replica -f schema\scripts\verify_roles.sql

# Optional: if Alembic uses a separate non-owner MIGRATION_DATABASE_URL login:
# & $psql -v ON_ERROR_STOP=1 -v node=primary -v migration_role=coffee_migrator -f schema\scripts\setup_roles.sql
# & $psql -v ON_ERROR_STOP=1 -v node=primary -v migration_role=coffee_migrator -f schema\scripts\verify_roles.sql
```

### Step 2: Set role passwords safely with `psql`'s `\password` (client-side SCRAM-SHA-256 hashing)

Never pass plaintext passwords in `psql -v` command-line arguments (visible in process listings) or `ALTER ROLE ... WITH PASSWORD '...'` SQL (logged in plain text when `log_statement = 'ddl'` is enabled). Instead, connect interactively as superuser and use **`\password <role>`**, which hashes each password on the client with `SCRAM-SHA-256` before sending the verifier to PostgreSQL:

```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h 127.0.0.1 -p 5432 -U postgres -d coffee_db
```

Inside `coffee_db=#`, run *(on replicas, only set `coffee_readonly` and `jc_monitor`)*:
```sql
\password coffee_app
\password coffee_readonly
\password jc_monitor
\password replicator
\q
```

> **Windows typing tip:** `\password <role>` hides all characters as you type (no `*` stars appear) and prompts twice to prevent typos. Once set, cluster-wide passwords are preserved automatically whenever you re-run `setup_roles.sql` after rebuilding a local dev database.

### Step 3: Verify real SCRAM-SHA-256 logins
Confirm each configured role can log in and receives its expected session default (`coffee_app`/`replicator` → `off`, `coffee_readonly`/`jc_monitor` → `on`):

```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h 127.0.0.1 -p 5432 -U coffee_app -d coffee_db -c "SELECT current_user, current_database(), current_setting('default_transaction_read_only') AS read_only;"
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h 127.0.0.1 -p 5432 -U coffee_readonly -d coffee_db -c "SELECT current_user, current_database(), current_setting('default_transaction_read_only') AS read_only;"
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h 127.0.0.1 -p 5432 -U jc_monitor -d coffee_db -c "SELECT current_user, current_database(), current_setting('default_transaction_read_only') AS read_only;"
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -h 127.0.0.1 -p 5432 -U replicator -d coffee_db -c "SELECT current_user, current_database(), current_setting('default_transaction_read_only') AS read_only;"
```

> **macOS / Linux equivalent:** Use `psql -v ON_ERROR_STOP=1 -v node=replica -f schema/scripts/setup_roles.sql`, `psql -v ON_ERROR_STOP=1 -v node=replica -f schema/scripts/verify_roles.sql`, and `\password <role>` inside `psql`.
>
> **Local-only security reminder (Gates 1–3):** Keep `listen_addresses = 'localhost'` until Gate 4 LAN testing. Only open `listen_addresses` and private-LAN `scram-sha-256` entries in `pg_hba.conf` during approved Gate 4 offline Wi-Fi integration.

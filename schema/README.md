# Schema & Alembic Migrations — Option B (`Windows 3 — Michell`)

> **Status:** **Gate 1 Locked (Rev `20261207_0001`) · Gate 2 Least-Privilege Roles Added (Issue #22)**  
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
├── models.py                                        # SQLAlchemy 2.x ORM models (Option B — 7 tables)
├── requirements.txt                                 # SQLAlchemy 2.x, Alembic, psycopg[binary]
├── migrations/
│   ├── env.py                                       # Resolves MIGRATION_DATABASE_URL -> DATABASE_URL -> PG*; localhost guardrail
│   ├── script.py.mako
│   └── versions/
│       └── 20261207_0001_initial_pickup_schema.py   # Initial Option B 7-table migration & downgrade
├── fixtures/
│   └── sample_pickup_seed.sql                       # Tiny deterministic Option B synthetic fixture
└── scripts/
    ├── setup_roles.sql                              # Idempotent 4-role least-privilege setup (no hardcoded passwords)
    ├── verify_roles.sql                             # 25 positive/negative least-privilege role verification tests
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

### Step 3: Apply Option B Migration `20261207_0001` (`upgrade head`)
```powershell
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini upgrade head
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini current
```
*Expected output:* `20261207_0001 (head)`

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

No application service, monitoring dashboard, or replication subscriber may connect as the `postgres` superuser. Run [`scripts/setup_roles.sql`](scripts/setup_roles.sql) after `alembic upgrade head` on **Windows 3 (Primary)** and again on **MacBook M2 (Replica A)** and **Windows 4 (Replica B)** in Gate 4.

### Role Privilege Matrix

| Role | Consumer | Role Attributes & Defaults | Allowed on `coffee_db` | Explicitly Blocked |
| --- | --- | --- | --- | --- |
| **`coffee_app`** | Menard FastAPI Write pool (`DATABASE_URL` / Gate 4 `:5433`) | `LOGIN`, no superuser/DDL/replication | `SELECT` on `branches, products`; `SELECT, UPDATE` on `branch_stock`; `SELECT, INSERT` on `users, pickup_orders, order_items`; `SELECT, INSERT, DELETE` on `user_sessions` | DDL (`CREATE`/`DROP`/`ALTER`), `DELETE` on `users`/`branch_stock`/`pickup_orders`/`order_items`, `UPDATE` on `products`/`pickup_orders`/`order_items`, `alembic_version` |
| **`coffee_readonly`** | Menard FastAPI Read-Replica pool (Gate 4 `:5434`) | `LOGIN`, `default_transaction_read_only = on` | `SELECT` on `branches, products, branch_stock, pickup_orders, order_items` + public columns `(user_id, email, full_name, is_synthetic, created_at)` of `users` | All DML/DDL writes, `users.password_hash`, `user_sessions`, `alembic_version` |
| **`jc_monitor`** | JC Benchmarks & Monitoring Dashboard (Windows 2) | `LOGIN`, `default_transaction_read_only = on`, member of `pg_monitor` | `SELECT` on `branches, products, branch_stock, pickup_orders, order_items, alembic_version` + `(user_id, is_synthetic, created_at)` of `users`; `pg_stat_*` / `pg_replication_slots` views | All DML/DDL writes, `users.password_hash`, `users.email`, `users.full_name`, `user_sessions` |
| **`replicator`** | Diane (Replica A) & Rei (Replica B) logical subscriptions (Gate 4) | `LOGIN`, `REPLICATION` (NOT superuser) | `SELECT` on the **6 published domain tables** (`users, branches, products, branch_stock, pickup_orders, order_items`) for initial table-sync `COPY` | All DML/DDL writes, `user_sessions` (Primary-only), `alembic_version` (per-node DDL) |

*(In Gate 4, HAProxy's `option pgsql-check user ...` on MacBook M2 can use `coffee_readonly` or a dedicated non-superuser health-check role scoped strictly to HAProxy's LAN IP in `pg_hba.conf`.)*

### Step 1: Set masked runtime passwords in Windows PowerShell (NEVER commit real passwords)
Run each 1-line prompt **separately** so PowerShell never consumes the next pasted line as a password *(use letters, numbers, and symbols like `@`, `_`, `-`, `!`, `#`; avoid double quotes `"` or spaces)*:

```powershell
# 1. Existing local postgres superuser password
$env:PGHOST="127.0.0.1"; $env:PGPORT="5432"; $env:PGUSER="postgres"; $env:PGDATABASE="coffee_db"; $env:PGCLIENTENCODING="UTF8"; $env:PGPASSWORD = [System.Net.NetworkCredential]::new("", (Read-Host "Enter postgres password" -AsSecureString)).Password
```
```powershell
# 2. Local password for coffee_app
$appPw = [System.Net.NetworkCredential]::new("", (Read-Host "Enter local password for coffee_app" -AsSecureString)).Password
```
```powershell
# 3. Local password for coffee_readonly
$roPw = [System.Net.NetworkCredential]::new("", (Read-Host "Enter local password for coffee_readonly" -AsSecureString)).Password
```
```powershell
# 4. Local password for jc_monitor
$monPw = [System.Net.NetworkCredential]::new("", (Read-Host "Enter local password for jc_monitor" -AsSecureString)).Password
```
```powershell
# 5. Local password for replicator
$replPw = [System.Net.NetworkCredential]::new("", (Read-Host "Enter local password for replicator" -AsSecureString)).Password
```

### Step 2: Apply `setup_roles.sql`, run the 25-check `verify_roles.sql`, and verify live logins
```powershell
$psql = "C:\Program Files\PostgreSQL\18\bin\psql.exe"

# Apply all 4 roles & least-privilege grants (pass -v *_pw on initial setup; omit -v *_pw to re-apply grants only)
& $psql -v ON_ERROR_STOP=1 `
  -v "app_pw=$appPw" -v "ro_pw=$roPw" -v "mon_pw=$monPw" -v "repl_pw=$replPw" `
  -f schema\scripts\setup_roles.sql

# Run all 25 positive/negative privilege tests inside a rolled-back transaction
& $psql -v ON_ERROR_STOP=1 -f schema\scripts\verify_roles.sql

# Verify real SCRAM-SHA-256 login + session default_transaction_read_only for all 4 roles
@(
  @{ User = "coffee_app";      Pw = $appPw  },
  @{ User = "coffee_readonly"; Pw = $roPw   },
  @{ User = "jc_monitor";      Pw = $monPw  },
  @{ User = "replicator";      Pw = $replPw }
) | ForEach-Object {
  $env:PGUSER = $_.User
  $env:PGPASSWORD = $_.Pw
  & $psql -v ON_ERROR_STOP=1 -c "SELECT current_user, current_database(), current_setting('default_transaction_read_only') AS read_only;"
}

# Clear all passwords from PowerShell memory
Remove-Item Env:PGPASSWORD, Env:PGUSER -ErrorAction SilentlyContinue
Remove-Variable appPw, roPw, monPw, replPw -ErrorAction SilentlyContinue
```

> **macOS / Linux equivalent:** Pass the same `-v app_pw="$APP_PW" -v ro_pw="$RO_PW" -v mon_pw="$MON_PW" -v repl_pw="$REPL_PW"` variables with `read -s` prompts to `psql -v ON_ERROR_STOP=1 -f schema/scripts/setup_roles.sql`, then run `psql -v ON_ERROR_STOP=1 -f schema/scripts/verify_roles.sql`.
>
> **Re-applying grants without changing passwords:** After rebuilding a dev database (`DROP DATABASE` → `CREATE DATABASE` → `alembic upgrade head`), simply run `psql -v ON_ERROR_STOP=1 -f schema/scripts/setup_roles.sql` with **no** `-v *_pw` flags — cluster-wide passwords are preserved while per-database grants are cleanly restored.
>
> **Local-only security reminder (Gates 1–3):** Keep `listen_addresses = 'localhost'` until Gate 4 LAN testing. Only open `listen_addresses` and private-LAN `scram-sha-256` entries in `pg_hba.conf` during approved Gate 4 offline Wi-Fi integration.

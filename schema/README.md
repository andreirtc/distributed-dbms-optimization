# Schema & Alembic Migrations — Option B (`Windows 3 — Michell`)

> **Status:** **Gate 1 Option B Proposal (Issue #3 / Issue #15)** — ready for team & project-lead review.  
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
$secure = Read-Host -Prompt "Enter local postgres password" -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new("", $secure).Password
```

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

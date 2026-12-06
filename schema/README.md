# Schema & Alembic Migrations — Windows 3 (Michell)

> **Status:** **Gate 1 Proposal (Issue #3)** — ready for team & project-lead review.  
> **Owner:** Michell — **Windows 3 (Michell)** (Primary PostgreSQL 18 Administrator)  
> **Related Docs:** [ERD & Normalization](../site-docs/erd.md) · [Data Mapping](../site-docs/data-mapping.md) · [Migration & Rollback Plan](../site-docs/migration-plan.md)

---

## 1. Directory Layout

```text
schema/
├── .gitignore                                       # Ignores local .venv/, __pycache__/, .env
├── README.md                                        # This guide
├── __init__.py
├── alembic.ini                                      # Alembic config (NO hardcoded passwords)
├── models.py                                        # SQLAlchemy 2.x ORM models (Tier 1 Core Pickup)
├── requirements.txt                                 # SQLAlchemy 2.x, Alembic, psycopg[binary]
├── migrations/
│   ├── env.py                                       # Reads DATABASE_URL; localhost-only guardrail
│   ├── script.py.mako
│   └── versions/
│       └── 20261207_0001_initial_pickup_schema.py   # Initial 10-table Tier 1 migration & downgrade
├── fixtures/
│   └── sample_pickup_seed.sql                       # Tiny fixed-seed synthetic pickup fixture
└── scripts/
    ├── verify_integrity.sql                         # 6 read-only zero-violation integrity checks
    └── verify_constraints.sql                       # 8 negative-constraint PostgreSQL tests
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
# Preview CREATE TABLE / constraint DDL
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini upgrade head --sql

# Preview DROP TABLE rollback DDL
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini downgrade head:base --sql
```

---

## 4. Local PostgreSQL 18 Verification on `coffee_db` (Windows PowerShell)

### Step 1: Set local PostgreSQL environment variables for this PowerShell session only
Using `PG*` environment variables (with a masked password prompt) works for **both** Alembic and `psql`, never prints your password on screen, and safely handles special characters like `@`, `#`, or `%` without URL-encoding:

```powershell
# Remove DATABASE_URL if set earlier
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue

$env:PGHOST = "localhost"
$env:PGPORT = "5432"
$env:PGUSER = "postgres"
$env:PGDATABASE = "coffee_db"
$secure = Read-Host -Prompt "Enter local postgres password" -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new("", $secure).Password
```

*(Alternatively, you may set `$env:DATABASE_URL = "postgresql+psycopg://postgres:PASSWORD@localhost:5432/coffee_db"`, remembering to URL-encode `@` as `%40` if your password contains `@`.)*

### Step 2: Apply Migration `20261207_0001` (`upgrade head`)
```powershell
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini upgrade head
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini current
```
*Expected output:* `20261207_0001 (head)`

### Step 3: Load the tiny fixed-seed synthetic fixture
```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -v ON_ERROR_STOP=1 -f schema\fixtures\sample_pickup_seed.sql
```
*Expected row counts:* `categories = 5`, `option_groups = 8`, `option_choices = 22`, `products = 7`, `product_option_groups = 30`, `branches = 3`, `branch_stock = 21`, `pickup_orders = 3`, `order_items = 5`, `order_item_options = 16`.

### Step 4: Run the 6 read-only integrity checks (must all report `0` violations)
```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -v ON_ERROR_STOP=1 -f schema\scripts\verify_integrity.sql
```

### Step 5: Run the 8 negative-constraint tests (proves PK/FK/CHECK/`ON DELETE RESTRICT` work)
```powershell
& "C:\Program Files\PostgreSQL\18\bin\psql.exe" -v ON_ERROR_STOP=1 -f schema\scripts\verify_constraints.sql
```
*Expected output:* `PASS Test 1` through `PASS Test 8` followed by `ALL 8 NEGATIVE CONSTRAINT TESTS PASSED.` and `ROLLBACK`.

### Step 6: Verify clean rollback (`downgrade base`) and re-upgrade (`upgrade head`)
```powershell
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini downgrade base
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini upgrade head
.\schema\.venv\Scripts\alembic.exe -c schema\alembic.ini current
```

### Step 7: Clear the password from your PowerShell session when finished
```powershell
Remove-Item Env:PGPASSWORD, Env:DATABASE_URL -ErrorAction SilentlyContinue
```

# Windows backend and storefront handoff

## Gate 1 database connection proposal

Ralph’s prototype uses psycopg directly with the libpq connection string `KRO_LOCAL_DATABASE_URL`. For the shared backend, propose SQLAlchemy 2.x with psycopg 3 and an environment-supplied `DATABASE_URL` in `postgresql+psycopg://` format. Use a least-privilege application role, one engine per process, and request-scoped sessions against one local PostgreSQL 18 instance at Gate 2. Bound connection timeouts and roll back failed checkouts. [SQLAlchemy engine configuration](https://docs.sqlalchemy.org/en/20/core/engines.html)

Michell and the team should review one Alembic migration history using the approved model metadata. Propose a separate, environment-supplied `MIGRATION_DATABASE_URL` for the role that changes the schema. Review each migration and recovery plan and test on an isolated database before deployment. Use the prototype’s `001_initial.sql` as review input. At Gate 4, consider a separate read endpoint for replica-safe queries. Checkout and immediate receipt reads stay on the primary. The settings and migration plan await team approval. [Alembic migration environment](https://alembic.sqlalchemy.org/en/latest/tutorial.html)

## Ralph’s Windows storefront build

Use a checkout containing handoff revision `564f979`. Build inputs under `experiments/kro-local/` are `storefront/template.html`, `storefront/app.js`, `storefront/checkout.css`, and `storefront/assets/`. The builder produces `site/index.html` with embedded media. The prototype seeds PostgreSQL from `catalog.json` and serves the generated page and API from the same origin. The handoff uses Python and PostgreSQL. Review React/Vite migration separately. [Ralph’s Windows runbook](https://github.com/andreirtc/distributed-dbms-optimization/blob/564f979/experiments/kro-local/README.md#windows-handoff-to-menard)

Once the team approves the run and an isolated local PostgreSQL 18 test database named `kro_local` is available, use PowerShell from the handoff checkout:

```powershell
Set-Location experiments/kro-local
python -m venv .venv
if ($LASTEXITCODE -ne 0) { throw 'Virtual environment creation failed.' }
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& $python prepare_storefront.py
if ($LASTEXITCODE -ne 0) { throw 'Storefront build failed.' }

$env:KRO_LOCAL_DATABASE_URL = 'host=127.0.0.1 port=55432 dbname=kro_local user=YOUR_LOCAL_ROLE'
$password = Read-Host 'Local test database password' -AsSecureString
try {
    $env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $password).Password
    & $python db.py
    if ($LASTEXITCODE -ne 0) { throw 'Prototype seed failed.' }
    & $python -m uvicorn main:app --host 127.0.0.1 --port 8000
} finally {
    Remove-Item Env:PGPASSWORD, Env:KRO_LOCAL_DATABASE_URL -ErrorAction SilentlyContinue
    Remove-Variable password -ErrorAction SilentlyContinue
}
```

Replace the example role and port. Use a fresh PowerShell session, a test role that can create the prototype tables, and a free port `8000`.

1. Expect 29 seeded products on a fresh database.
2. Open `http://127.0.0.1:8000/api/v1/health` and expect HTTP 200 with `{"status":"ok"}`.
3. Open `http://127.0.0.1:8000/`, search for Butter Croissant, choose a branch and pickup time, and submit one test order. Verify the saved branch and total. Fetch the receipt by UUID and verify an identical retry preserves the stock count after the first debit.

The Windows storefront and PostgreSQL smoke test are pending a running isolated database and Gate 2 integration.

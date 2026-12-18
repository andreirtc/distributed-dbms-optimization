# Gate 2 backend on Windows 1

Run from the repository root with Python 3.11+ and a local PostgreSQL 18 server. Use Michell’s approved [migration](../schema/README.md) and [catalog seeder](../scripts/data/README.md) to prepare `coffee_db`. The API uses the merged [Gate 1 contract](../site-docs/api-contract.md).

## Install, build, and run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -B frontend\build.py
.\.venv\Scripts\python.exe -B -m uvicorn backend.main:app --env-file .env --host 127.0.0.1 --port 8000
```

Reuse the existing virtual environment if it is already set up. Before running Uvicorn, create a local `.env` using [the template](../.env.example). Set `DATABASE_URL` to the least-privilege application role. Keep `MIGRATION_DATABASE_URL` and migration credentials in the administrator’s migration environment.

Use the [approved role setup](../schema/README.md) to grant `coffee_app` access. The app can read and insert orders and their line items. Checkout calculates the final receipt total before inserting the order. The app can update `branch_stock.quantity` and delete sessions. Use the separate migration role to change tables and load the development seed.

`STOREFRONT_ORIGIN` defaults to `http://127.0.0.1:8000`. Open that exact address for loopback development. Account and order requests outside loopback require HTTPS. Serve the storefront and the API on the same origin so the browser can send session cookies. The single-worker development server applies per-client in-memory limits to login and registration.

## Verify in PowerShell

### Gate 4 read and write routing

Set `WRITE_DATABASE_URL` to Diane's approved HAProxy host on port `5433`, using
`coffee_app`. Set `READ_DATABASE_URL` to the same host on port `5434`, using
`coffee_readonly`. Obtain credentials privately and put them in your ignored
`.env`. The commented examples in the root template show the URL format.

`WRITE_DATABASE_URL` takes precedence over `DATABASE_URL`. An omitted read URL
uses the write engine, supporting the single-node setup. A configured read pool
uses read-only transactions. Catalog requests use that pool. Account operations,
session checks, checkout, receipts and order history use the write pool.
Database readiness checks primary writability and connectivity to the configured
read pool. An unreachable read endpoint returns HTTP `503` for readiness and
catalog requests. Process health continues to report whether FastAPI is running.

After JC approves the routing PR and Diane provides her HAProxy address, restart
the HTTPS service with the existing local certificate and a
`STOREFRONT_ORIGIN` matching the actual LAN URL. Recheck the network adapter,
certificate IP and firewall scope if the team changes routers or uses Ethernet.

Verify catalog access, registration, login, checkout, order history and receipt
retrieval from another laptop. With Ralph and JC, observe actual HAProxy
connections and replica reads while writes reach Michell's primary. Connection
pooling reuses TCP connections, so read distribution depends on connection
creation and lifetime. During a replica stop, existing connections may fail
and return `503` before HAProxy health checks and pool reconnection recover.

Run the isolated regression suite with the existing command below. It verifies
configuration precedence, read-only catalog routing, primary account/order
operations, and behavior when the read endpoint is unavailable.

```powershell
curl.exe -i http://127.0.0.1:8000/health
curl.exe -i http://127.0.0.1:8000/api/v1/health
(Invoke-RestMethod http://127.0.0.1:8000/api/v1/catalog).products.Count
```

Expect HTTP `200` with `{"status":"ok"}` from each health check when the configured PostgreSQL primary accepts writes, and `120` catalog products with the full seed. `/health` works without a database. `/api/v1/health` returns `503` when the configured database is unavailable or read-only. Browse to `http://127.0.0.1:8000/` for the bundled storefront.

## Run automated tests

Provision a separate local database named `coffee_gate2_test` with the same migration, 120-item catalog, and application grants. Put its app URL in the ignored `.env.gate2-test` file under `GATE2_TEST_DATABASE_URL`, or set that variable in your test shell. These tests create test accounts and orders and exercise stock updates on that database.

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-test.txt
.\.venv\Scripts\python.exe -B -m unittest backend.test_api -v
.\.venv\Scripts\python.exe -B -m unittest discover -s frontend\tests -v
```

Look for passing account, receipt-ownership, retry, rollback, and concurrent checkout tests, as well as the read-only, lock timeout, and stale-cookie checks. Without the separate test URL, only the database-independent test runs and the PostgreSQL suite reports a skip.

## Defense practice

- **What prevents overselling?** PostgreSQL locks the branch’s product stock rows in sorted order. A competing checkout waits and then sees the quantity left by the committed order.
- **What if the network cuts out during checkout?** PostgreSQL commits the order and stock together. The same authorized UUID and payload return the saved receipt on retry.
- **What if checkout waits too long for a lock?** The checkout transaction waits up to two seconds for a lock. All database connections also have a five-second per-statement timeout. On either timeout, checkout rolls back and returns HTTP `503`, so the browser can retry using the same order ID.
- **Why save the option label and unit price?** The receipt must still show what was purchased if the menu changes later.

# kro. local pickup

The first database-backed storefront milestone for Ralph. The approved kro. preview supplies the landing page, packaging, shelves, About, pickup panels, and drink customizer. FastAPI serves the 29 existing products, three pickup branches, and pickup times. The browser searches that menu by product name, description, or category. Checkout reads prices from PostgreSQL, saves the selected options and receipt, and debits branch stock in one transaction. Pay at pickup is the operating assumption for this version.

This experiment runs on Chromebook (Ralph) against a separate loopback database named `kro_local`. The shared schema and API proposal remains subject to team review. The 120-product menu, accounts, order history, synthetic benchmark dataset, and load testing are later milestones.

## Run on Chromebook (Ralph)

With the existing Python virtual environment and PostgreSQL server tools, run from the repository root:

```bash
bash experiments/kro-local/run_local.sh
```

Open [the storefront](http://127.0.0.1:8000/) and [the database readiness check](http://127.0.0.1:8000/api/v1/health). A working instance returns `{"status":"ok"}` and shows 29 seeded products. The launcher creates a dedicated PostgreSQL cluster under `${XDG_STATE_HOME:-$HOME/.local/state}/kro-storefront`. Future starts reuse that cluster and its orders and stock. The API listens on 127.0.0.1, and PostgreSQL uses a private Unix socket with peer authentication. PostgreSQL verifies the local Linux account, and the app role has only the read and checkout permissions the prototype needs.

To keep the app running when the terminal closes, start it with the following command instead of the foreground command:

```bash
systemd-run --user --unit=kro-local-pickup /bin/bash "$PWD/experiments/kro-local/run_local.sh"
systemctl --user status kro-local-pickup.service
```

If the unit already exists, use `systemctl --user restart kro-local-pickup.service`. After a Linux restart, run the start command again from the repo root. To stop the background instance, run `systemctl --user stop kro-local-pickup.service`.

### Manual loopback setup

Use the Chromebook Linux terminal. Prerequisites are Python 3.11+, working `venv`, and PostgreSQL server tools. If Python venv or PostgreSQL is missing in Debian Linux, the packages are `python3-venv` and `postgresql`.

The repository includes the approved template and its media under `storefront/`. The builder creates `site/index.html` with all media embedded so it works offline. You can pass a path to another approved export when checking a design revision.

From the repository root:

```bash
cd experiments/kro-local
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python prepare_storefront.py
```

Create a dedicated PostgreSQL cluster. Run `initdb` and `createdb` once. Use `pg_ctl … start` to start an existing cluster. The cluster listens on a separate port with local test data. The `-k` option puts the socket and its lock file in your writable cluster directory. Pick a new password when prompted by `initdb`.

```bash
KRO_PG_BIN="$(find /usr/lib/postgresql -path '*/bin/initdb' | sort -V | tail -n 1 | xargs -r dirname)"
"$KRO_PG_BIN/initdb" -D "$HOME/kro-local-pg" -U kro_local --auth=scram-sha-256 --pwprompt
"$KRO_PG_BIN/pg_ctl" -D "$HOME/kro-local-pg" -l "$HOME/kro-local-pg/server.log" -o "-h 127.0.0.1 -p 55432 -k '$HOME/kro-local-pg'" start
"$KRO_PG_BIN/createdb" -h 127.0.0.1 -p 55432 -U kro_local kro_local
```

Set the connection details and run the seed and API in the same terminal. Keep the password out of repository files.

```bash
export KRO_LOCAL_DATABASE_URL='host=127.0.0.1 port=55432 dbname=kro_local user=kro_local'
read -rsp "Local kro. database password: " PGPASSWORD
printf '\n'
export PGPASSWORD
python db.py
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open [the local storefront](http://127.0.0.1:8000/) and place a pickup order. The seed reports 29 products and starts each branch with 30 units per product. Running the seed again preserves existing stock. The [API documentation](http://127.0.0.1:8000/docs) is available while the server runs.

### Windows handoff to Menard

Use a dedicated local `kro_local` test database and its test role on PostgreSQL 18. Replace the port and role below with those of that database. Have Michell and the team review the schema before deploying it to a shared instance.

```powershell
Set-Location experiments/kro-local
py -3 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements.txt
& $python prepare_storefront.py
$env:KRO_LOCAL_DATABASE_URL = 'host=127.0.0.1 port=55432 dbname=kro_local user=kro_local'
$password = Read-Host "Local test database password" -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $password).Password
try {
    & $python db.py
    if ($LASTEXITCODE -ne 0) { throw 'The local seed failed.' }
    & $python -m uvicorn main:app --host 127.0.0.1 --port 8000
} finally {
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    Remove-Variable password -ErrorAction SilentlyContinue
}
```

Expect the seed to report 29 products. Open `http://127.0.0.1:8000/api/v1/health` and expect `{"status":"ok"}`. In the storefront, search for Butter Croissant, check out, and verify that the receipt shows the selected branch and saved total. These steps are for Menard to verify on Windows.

## Verification

- `python -m unittest test_checkout.py` checks customization validation, server-side prices, and quantities across cart lines.
- With Uvicorn running against local test data, open a second terminal to test the app against PostgreSQL. The checker creates one pickup order for a warmed Butter Croissant, submits the same reference twice concurrently, fetches the receipt, and verifies that an oversize order leaves stock unchanged. A passing run ends with `PostgreSQL checkout passed`.
- In the browser, select a drink, switch to Hot and 16 oz, add it to the order, choose a branch and time, and place the order. Expect a pickup confirmation with the stored total and order reference.

For the launcher’s private database, run from the repo root:

```bash
KRO_DEMO_SOCKET="${XDG_STATE_HOME:-$HOME/.local/state}/kro-storefront/socket"
KRO_LOCAL_DATABASE_URL="host='$KRO_DEMO_SOCKET' port=55437 dbname=kro_local user=kro_demo_app" \
  experiments/kro-local/.venv/bin/python -B experiments/kro-local/verify_db.py
```

For the manual loopback database, use its own connection details:

```bash
cd "$HOME/distributed-dbms-optimization/experiments/kro-local"
source .venv/bin/activate
export KRO_LOCAL_DATABASE_URL='host=127.0.0.1 port=55432 dbname=kro_local user=kro_local'
read -rsp "Local kro. database password: " PGPASSWORD
printf '\n'
export PGPASSWORD
python verify_db.py
```

## Team review

[Ralph’s handoff](RALPH-HANDOFF.md) maps the current tables and storefront inputs, records local verification, and lists the next evidence for each team issue.

This experiment proposes product-to-option-group mappings, branch stock keyed by branch and product, and orders with line items and selected options. Prices use integer centavos. The starting menu comes from `catalog.json`. The schema is in `migrations/001_initial.sql`.

The API exposes `GET /api/v1/catalog`, `POST /api/v1/orders`, and `GET /api/v1/orders/{order_id}`. An order submits a UUID, a branch code, a pickup slot, and item quantities and choice indices. The server returns the saved receipt. A stock conflict returns HTTP 409 with the amount left at that branch. The proposal needs review before it becomes a shared team contract.

## DBMS demo questions

- **How does checkout prevent overselling?** It locks the selected branch’s stock rows, checks quantities across all cart lines, and updates those rows before committing.
- **What happens when checkout fails halfway?** A rollback removes the pending order and keeps stock intact.
- **What happens if a customer retries?** The same reference and payload return the saved receipt. The same reference with a changed payload returns a conflict.
- **Why save the unit price and option labels on the order?** The receipt keeps the purchase details when the current menu changes.

# Locust HTTP Load Tests (`benchmarks/locust/`)

> **Owner:** Ralph (`@andreirtc`, Chromebook) · **Coordinated with:** JC (`benchmarks/sql/`) & Menard (`backend/`).
> **Rule (`AGENTS.md` #7):** Zero artificial delays, zero fabricated results. Run the **exact same command** on the **exact same dataset** before and after Alembic Migration #2 (`CREATE INDEX` + `ANALYZE`) and again in Gate 4 over offline LAN.

---

## 1. Install Locust in an Isolated Virtual Environment

### Chromebook / Linux / macOS
```bash
python3 -m venv .venv-locust
source .venv-locust/bin/activate
python3 -m pip install -r benchmarks/locust/requirements.txt
```

### Windows PowerShell
```powershell
py -3 -m venv .venv-locust
.\.venv-locust\Scripts\Activate.ps1
python -m pip install -r benchmarks\locust\requirements.txt
```

---

## 2. Environment Variables (Optional Tuning)

| Variable | Default | Purpose |
|---|---|---|
| `KRO_DEMO_EMAIL` | *(unset)* | Existing local account email (e.g. a seeded demo user with synthetic history) to exercise `GET /api/v1/me/orders` (page 1 & page 2 cursor pagination). Leave **both** `KRO_DEMO_EMAIL` and `KRO_DEMO_PASSWORD` unset for an intentional guest-only run. |
| `KRO_DEMO_PASSWORD` | *(unset)* | Password for `KRO_DEMO_EMAIL` (never commit real passwords). Whenever credentials are set, Locust fails the run (exit code `1`) if login fails (including `429` or missing `kro_session` cookie) or if `0` `/api/v1/me/orders` requests succeed. |
| `KRO_SHARE_AUTH_COOKIE` | `1` | Logs in once and shares the session cookie across virtual users so Menard's `20/min` `AuthLimiter` is not tripped |
| `KRO_ENABLE_WRITES` | `1` | Set to `0` for pure read-only comparison (`catalog`, `health`, `me/orders`) without mutating `branch_stock` |
| `KRO_ALLOW_409` | `1` | Classifies expected `Insufficient stock for ...` `409 Conflict` responses under separate `POST /api/v1/orders (<role> - stock 409)` stats so completed-order throughput stays distinct; unexpected `409` conflicts still fail (set `0` to fail all `409`s) |
| `KRO_BRANCH` | *(weighted random)* | Pin all checkouts to one branch (e.g. `sta-mesa`) |
| `KRO_ORIGIN` | *(same as `--host`)* | Explicit `Origin` header if the backend's `STOREFRONT_ORIGIN` differs from `--host` |
| `KRO_VERIFY_TLS` | `1` | Set to `0` only when hitting a local self-signed HTTPS certificate over offline LAN in Gate 4 |
| `KRO_WAIT_MIN` / `KRO_WAIT_MAX` | `0.2` / `0.8` | Think-time seconds between tasks per virtual user |
| `KRO_RNG_SEED` | *(unset)* | Optional integer seed making generated checkout payload contents reproducible per user/worker (Locust task scheduling and wait times still use global `random`) |

---

## 3. Run Controlled Before / After Benchmarks (Gate 3 — Acts 2 & 3)

### Read-Focused Before/After Index Proof (Recommended First — Zero Stock Exhaustion)
Set `KRO_ENABLE_WRITES=0` and pass `ana.demo@example.com` (from `schema/fixtures/sample_pickup_seed.sql`, loaded **before** `--stage 1m` so Ana owns ~3,750 orders — 75% of every 200th order) so `GET /api/v1/me/orders` directly exercises `pickup_orders` before and after Migration #2 (`idx_pickup_orders_user_created_id`).

> **Demo Password Prerequisite:** `sample_pickup_seed.sql` ships `ana.demo@example.com` with a placeholder hash so it cannot log in out of the box. Before running Locust, run this inside the **backend** (or `schema`) virtual environment — `.venv-locust` does not install `psycopg`. `OWNER_DSN` must be a plain libpq DSN (`postgresql://...`, **not** `postgresql+psycopg://...`):
> ```powershell
> # Windows PowerShell (inside backend\.venv on Windows 1 or schema\.venv on Windows 3):
> pip install argon2-cffi
> $env:OWNER_DSN = "postgresql://postgres:<PASSWORD>@127.0.0.1:5432/coffee_db"
> python -c "import getpass, os, psycopg; from argon2 import PasswordHasher; h = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1).hash(getpass.getpass('Ana demo pw: ')); conn = psycopg.connect(os.environ['OWNER_DSN'], autocommit=True); print('updated:', conn.execute('UPDATE users SET password_hash=%s WHERE email=%s', (h, 'ana.demo@example.com')).rowcount)"
> ```
> **LAN HTTPS & Origin Prerequisite (Issue #36):** Menard's Windows 1 backend serves Acts 2–4 over **LAN HTTPS on port `8443`** so Ralph can run Locust from the Chromebook (`backend/auth.py` blocks plain HTTP outside loopback). Ensure `STOREFRONT_ORIGIN` on Windows 1 matches `--host` **exactly** (`https://<MENARD_LAN_IP>:8443`), and pass `KRO_VERIFY_TLS=0` when using the local self-signed LAN certificate.
>
> **Measurement Discipline:** Run **both** the isolated 1-user `--tags history` check (pure query latency without queueing) **and** the 25-user concurrent run — **3 repeats each** — and report **median, p95, and failure rate** from the **`GET /api/v1/me/orders (page 1)`** row (not `Aggregated`, because `--reset-stats` fires before `on_start` finishes so initial login/catalog requests can still appear in `Aggregated`).

```bash
# Act 2 — BEFORE Migration #2 (Unindexed Baseline)
# 1) Isolated 1-user pure /me/orders latency (no catalog mix, no queueing):
KRO_ENABLE_WRITES=0 KRO_VERIFY_TLS=0 KRO_DEMO_EMAIL="ana.demo@example.com" KRO_DEMO_PASSWORD="<DEMO_PASSWORD>" \
  locust -f benchmarks/locust/locustfile.py \
  --host https://<MENARD_LAN_IP>:8443 \
  --headless -u 1 --tags history --reset-stats -t 60s \
  --csv /tmp/locust_act2_before_u1

# 2) 25-user concurrent read load:
KRO_ENABLE_WRITES=0 KRO_VERIFY_TLS=0 KRO_DEMO_EMAIL="ana.demo@example.com" KRO_DEMO_PASSWORD="<DEMO_PASSWORD>" \
  locust -f benchmarks/locust/locustfile.py \
  --host https://<MENARD_LAN_IP>:8443 \
  --headless -u 25 -r 5 --reset-stats -t 60s \
  --csv /tmp/locust_act2_before_u25

# ... Apply Alembic Migration #2 (3 composite indexes + ANALYZE) ...

# Act 3 — AFTER Migration #2 (EXACT same commands on EXACT same dataset!)
KRO_ENABLE_WRITES=0 KRO_VERIFY_TLS=0 KRO_DEMO_EMAIL="ana.demo@example.com" KRO_DEMO_PASSWORD="<DEMO_PASSWORD>" \
  locust -f benchmarks/locust/locustfile.py \
  --host https://<MENARD_LAN_IP>:8443 \
  --headless -u 1 --tags history --reset-stats -t 60s \
  --csv /tmp/locust_act3_after_u1

KRO_ENABLE_WRITES=0 KRO_VERIFY_TLS=0 KRO_DEMO_EMAIL="ana.demo@example.com" KRO_DEMO_PASSWORD="<DEMO_PASSWORD>" \
  locust -f benchmarks/locust/locustfile.py \
  --host https://<MENARD_LAN_IP>:8443 \
  --headless -u 25 -r 5 --reset-stats -t 60s \
  --csv /tmp/locust_act3_after_u25
```

### Mixed Read + Transactional Checkout Load (Gate 4 Offline LAN)
> **HTTPS & Origin Prerequisite (`backend/auth.py`):** The merged backend enforces `require_private_transport` and `require_storefront_origin`, which **reject protected routes (`/api/v1/auth/*`, `/api/v1/me/orders`, `/api/v1/orders`) over plain HTTP outside loopback (`127.0.0.1`)**.
> Before running Gate 4 over LAN from the Chromebook:
> 1. Serve Menard's Windows 1 backend over **HTTPS** on the LAN (e.g. a local LAN TLS certificate on port `8443` via Uvicorn SSL or reverse proxy).
> 2. Start the backend with `STOREFRONT_ORIGIN=https://<MENARD_LAN_IP>:8443` matching `--host` (or pass matching `KRO_ORIGIN`).
> 3. If using a local self-signed LAN certificate, set `KRO_VERIFY_TLS=0` on the Locust command.

```bash
# Guest-only mixed LAN run (leave KRO_DEMO_EMAIL/KRO_DEMO_PASSWORD unset):
KRO_ENABLE_WRITES=1 KRO_VERIFY_TLS=0 \
  locust -f benchmarks/locust/locustfile.py \
  --host https://<MENARD_LAN_IP>:8443 \
  --headless -u 30 -r 5 -t 60s \
  --csv /tmp/locust_gate4_lan
```

*(Note: Never commit large CSV result files to Git — copy only summary tables into `site-docs/`.)*

---

## 4. Offline Unit Tests (Zero Locust or PostgreSQL Required)
```bash
python3 -B -m unittest discover -s benchmarks/locust -v
```
Validates that every generated checkout payload, `X-Guest-Receipt-Token` header, `Origin` header, hot-drink-no-ice option selection, rate-limited (`429`) shared-login failure gate, and `409` stock-shortage classification matches `backend/orders.py` and `backend/auth.py` 1-to-1 across all 120 products in `scripts/data/catalog_120.json`.

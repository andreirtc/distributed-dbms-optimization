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
| `KRO_DEMO_EMAIL` | *(unset)* | Existing local account email (e.g. a seeded demo user with synthetic history) to exercise `GET /api/v1/me/orders` (page 1 & page 2 cursor pagination!) |
| `KRO_DEMO_PASSWORD` | *(unset)* | Password for `KRO_DEMO_EMAIL` (never commit real passwords) |
| `KRO_SHARE_AUTH_COOKIE` | `1` | Logs in once and shares the session cookie across virtual users so Menard's `20/min` `AuthLimiter` is not tripped |
| `KRO_ENABLE_WRITES` | `1` | Set to `0` for pure read-only comparison (`catalog`, `health`, `me/orders`) without mutating `branch_stock` |
| `KRO_ALLOW_409` | `1` | Counts `409 Conflict` stock exhaustion as expected `FOR UPDATE` protection instead of a failure |
| `KRO_BRANCH` | *(weighted random)* | Pin all checkouts to one branch (e.g. `sta-mesa`) |
| `KRO_WAIT_MIN` / `KRO_WAIT_MAX` | `0.2` / `0.8` | Think-time seconds between tasks per virtual user |

---

## 3. Run Controlled Before / After Benchmarks (Gate 3 — Acts 2 & 3)

### Read-Focused Before/After Index Proof (Recommended First — Zero Stock Exhaustion)
Set `KRO_ENABLE_WRITES=0` and pass an authenticated account that owns orders in the 500k–1M dataset so `GET /api/v1/me/orders` directly exercises `pickup_orders` before and after Migration #2 (`idx_pickup_orders_user_created_id`):

```bash
# Act 2 — BEFORE Migration #2 (Unindexed Baseline)
KRO_ENABLE_WRITES=0 KRO_DEMO_EMAIL="ana@example.com" KRO_DEMO_PASSWORD="<DEMO_PASSWORD>" \
  locust -f benchmarks/locust/locustfile.py \
  --host http://127.0.0.1:8000 \
  --headless -u 25 -r 5 -t 60s \
  --csv /tmp/locust_act2_before

# ... Apply Alembic Migration #2 (3 composite indexes + ANALYZE) ...

# Act 3 — AFTER Migration #2 (EXACT same command on EXACT same dataset!)
KRO_ENABLE_WRITES=0 KRO_DEMO_EMAIL="ana@example.com" KRO_DEMO_PASSWORD="<DEMO_PASSWORD>" \
  locust -f benchmarks/locust/locustfile.py \
  --host http://127.0.0.1:8000 \
  --headless -u 25 -r 5 -t 60s \
  --csv /tmp/locust_act3_after
```

### Mixed Read + Transactional Checkout Load (Gate 3 / Gate 4 Offline LAN)
```bash
# Point --host to Menard's Windows 1 LAN IP in Gate 4 (e.g. http://192.168.1.10:8000)
KRO_ENABLE_WRITES=1 \
  locust -f benchmarks/locust/locustfile.py \
  --host http://<MENARD_LAN_IP>:8000 \
  --headless -u 30 -r 5 -t 60s \
  --csv /tmp/locust_gate4_lan
```

*(Note: Never commit large CSV result files to Git — copy only summary tables into `site-docs/`.)*

---

## 4. Offline Unit Tests (Zero Locust or PostgreSQL Required)
```bash
python3 -B -m unittest discover -s benchmarks/locust -v
```
Validates that every generated checkout payload, `X-Guest-Receipt-Token` header, `Origin` header, and hot-drink-no-ice option selection matches `backend/orders.py` and `backend/auth.py` 1-to-1 across all 120 products in `scripts/data/catalog_120.json`.

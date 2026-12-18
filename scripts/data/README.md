# Synthetic Data Generator & Streaming `COPY` Loader (`scripts/data/`)

**Owner:** Ralph (Chromebook) — *Run bulk stages (`10k`, `100k`, `500k`, `1m`) on **Windows 3 (Michell)**, never on Chromebook or Windows 2 (JC).*

## Required Execution Order (Important!)
1. **First:** Seed the Option B catalog (`scripts/data/seed_catalog.py --catalog 120` from PR #19) so all 120 products & 3 branches exist in PostgreSQL.
2. **Second:** Run `scripts/data/generate_synthetic_orders.py --stage ...` to stream synthetic `users`, `pickup_orders`, and `order_items` across those 120 products.
3. **Third:** Run `schema/scripts/verify_integrity.sql` and confirm `violations = 0` on all 6 checks.
4. **Gate 4 order (Rei's note on #4):** Finish the 100K–1M synthetic loads on Primary **before** Replica A and Replica B create their subscriptions so initial sync (`copy_data = true`) transfers them in one bulk pass.

## What This Script Does (Plain English)
- Generates **deterministic, fixed-seed synthetic data** (`is_synthetic = true`) matching our merged **Option B 7-table schema** (`schema/models.py`, Revision `20261207_0001`).
- Reads your live `branches` and `products` (sorted deterministically by `branch_code` / `product_slug`, independent of `position`) directly from PostgreSQL.
- Streams rows directly into PostgreSQL via reusable session `TEMP` tables (`ON COMMIT DELETE ROWS`) and **`COPY ... FROM STDIN`** in committed batches:
  1. `users` *(parent first)*
  2. `pickup_orders` + `order_items` *(uses `INSERT INTO pickup_orders ... ON CONFLICT DO NOTHING RETURNING order_id` joined to `order_items`, so reruns can never append extra lines to an already-saved order even if the catalog changed)*
- **Server-side safety guardrails (checked BEFORE any write):**
  - Accepts `PG*` env vars, standard `postgresql://` DSNs, or SQLAlchemy `postgresql+psycopg://` URLs.
  - Verifies the actual connected PostgreSQL server via `inet_server_addr()` (refuses remote hosts unless `--allow-remote` is passed).
  - **Always refuses** to write if `default_transaction_read_only = on`, `pg_is_in_recovery() = true`, or `pg_subscription` has rows (protecting Gate 4 logical replicas from PK conflicts and stalled apply workers!).
- Automatically runs `ANALYZE` at the end so JC's `EXPLAIN (ANALYZE, BUFFERS)` plans use fresh row statistics.
- Routes a slice of orders to Ana (`11111111-1111-4111-8111-000000000001`) and pins end timestamps at `2026-11-30T23:59:59+08:00` so JC's `benchmarks/sql/workloads.sql` defaults work immediately on any date.

## Presets (`--stage`)
| Stage | Synthetic Users | Synthetic Orders | Approx. `order_items` | Recommended Node |
|---|---:|---:|---:|---|
| `tiny` | 50 | 500 | ~1,000 | Any local dev laptop |
| `10k` | 2,000 | 10,000 | ~20,000 | Windows 3 (Michell) |
| `100k` | 10,000 | 100,000 | ~200,000 | Windows 3 (Michell) — Gate 3 Step 1 |
| `500k` | 25,000 | 500,000 | ~1,000,000 | Windows 3 (Michell) — Gate 3 Step 2 |
| `1m` | 50,000 | 1,000,000 | ~2,000,000 | Windows 3 (Michell) — Gate 3 Full |

---

## 1. Test Safely on Chromebook / Any Laptop (Zero Database Required)

```bash
python3 -m unittest discover -s scripts/data -v
python3 scripts/data/generate_synthetic_orders.py --stage tiny --dry-run
```

---

## 2. Run Staged Bulk Load on Windows 3 (Michell — PostgreSQL 18)

Prerequisite: `coffee_db` already has `alembic -c schema/alembic.ini upgrade 20261207_0001` applied (keep unindexed for Act 2 baseline; apply `upgrade head` in Act 3/Gate 4), using `schema/.venv` (which includes `psycopg`).

```powershell
# Use your local PostgreSQL connection details (never commit real passwords)
$env:PGHOST = "127.0.0.1"
$env:PGPORT = "5432"
$env:PGDATABASE = "coffee_db"
$env:PGUSER = "postgres"
$pw = Read-Host "Local PostgreSQL password" -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $pw).Password

try {
    # 1. Seed the 120-product Option B catalog FIRST (PR #19)
    .\schema\.venv\Scripts\python.exe scripts\data\seed_catalog.py --catalog 120

    # 2. Load synthetic orders in stages (tiny -> 10k -> 100k -> 500k/1m after checking disk & WAL)
    .\schema\.venv\Scripts\python.exe scripts\data\generate_synthetic_orders.py --stage 10k

    # 3. Verify ALL 6 Option B integrity checks return violations = 0
    psql -v ON_ERROR_STOP=1 -f schema\scripts\verify_integrity.sql
} finally {
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    Remove-Variable pw -ErrorAction SilentlyContinue
}
```

> **Gate 3 discipline:** Measure JC's `benchmarks/sql/workloads.sql` **before** creating Gate 3 composite indexes, then apply the approved index migration (`0002_*`), run `ANALYZE`, and re-run the exact same workloads on the exact same dataset.

---

## Defense Q&A
1. **Why use PostgreSQL `COPY` instead of 1,000,000 individual `INSERT` statements?**
   `COPY` streams rows in bulk with minimal per-row SQL parsing and network round-trips, making loading 10×–50× faster while still checking every PK, FK, and `CHECK` constraint.
2. **Why insert `order_items` using `WITH inserted_orders AS (... ON CONFLICT DO NOTHING RETURNING order_id)`?**
   It keeps reruns idempotent *without* risking receipt corruption: if an order already exists, `RETURNING order_id` excludes it so zero extra lines can be appended to an old order even if the menu catalog changed.
3. **Why must the loader refuse to run against a logical replication subscriber (`pg_subscription > 0`)?**
   Direct writes on a subscriber collide with incoming Primary rows on Primary Keys, causing the replica apply worker to stall in a retry loop while WAL piles up on the Primary's disk.
4. **Why pin `--seed` and `--as-of 2026-11-30T23:59:59+08:00`?**
   Fixed seeds guarantee reproducible UUIDs and distributions across trials, and a fixed end date ensures JC's 30-day window queries scan the exact same slice of orders regardless of the calendar day.

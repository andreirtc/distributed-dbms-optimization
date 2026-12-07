# Synthetic Data Generator & Streaming `COPY` Loader (`scripts/data/`)

**Owner:** Ralph (Chromebook) — *Run bulk stages (`10k`, `100k`, `500k`, `1m`) on **Windows 3 (Michell)**, never on Chromebook or Windows 2 (JC).*

## What This Script Does (Plain English)
- Generates **deterministic, fixed-seed synthetic data** (`is_synthetic = true`) matching our merged **Option B 7-table schema** (`schema/models.py`, Revision `20261207_0001`).
- Reads your live `branches` and `products` (including `options_json`) directly from PostgreSQL — works with 7 sample items, 29 items, or 120 items with zero code edits.
- Streams rows directly into PostgreSQL using **`COPY ... FROM STDIN`** through temporary staging tables (`INSERT ... ON CONFLICT DO NOTHING`) in committed batches:
  1. `users` *(parent first)*
  2. `pickup_orders` *(both logged-in users and 25% guest orders with 64-char `guest_receipt_token_hash`)*
  3. `order_items` *(1-based `line_number`, valid `selected_options` JSONB, never `"ice"` on `"Hot"` drinks, exact `total_cents`)*
- Never writes huge CSV files to disk, and automatically runs `ANALYZE` when done so JC's `EXPLAIN (ANALYZE, BUFFERS)` plans use fresh statistics.
- Routes a slice of orders to Ana (`11111111-1111-4111-8111-000000000001`) and ends timestamps at `2026-11-30T23:59:59+08:00` so JC's `benchmarks/sql/workloads.sql` defaults work immediately and reproducibly on any date.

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

Prerequisite: `coffee_db` already has `alembic upgrade head` and `schema/fixtures/sample_pickup_seed.sql` (or the full catalog seed) loaded, using `schema/.venv` (which already includes `psycopg`).

```powershell
# Use your local PostgreSQL connection details (never commit real passwords)
$env:PGHOST = "127.0.0.1"
$env:PGPORT = "5432"
$env:PGDATABASE = "coffee_db"
$env:PGUSER = "postgres"
$pw = Read-Host "Local PostgreSQL password" -AsSecureString
$env:PGPASSWORD = [System.Net.NetworkCredential]::new('', $pw).Password

try {
    # 1. Start small (tiny -> 10k -> 100k -> 500k/1m after checking disk & WAL)
    .\schema\.venv\Scripts\python.exe scripts\data\generate_synthetic_orders.py --stage 10k

    # 2. Verify ALL 6 Option B integrity checks return violations = 0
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
2. **Why stage through `CREATE TEMP TABLE ... ON COMMIT DROP` + `ON CONFLICT DO NOTHING`?**
   It keeps bulk `COPY` speed while making the loader **idempotent/restartable**: re-running the same `--seed` and `--stage` won't crash on duplicate keys or double-count orders.
3. **Why pin `--seed` and `--as-of 2026-11-30T23:59:59+08:00`?**
   Fixed seeds make UUIDs, user distributions, and order totals 100% reproducible across trials; a fixed end timestamp guarantees JC's 30-day window queries scan the exact same rows regardless of what calendar day we demo.
4. **Why not store the generated dataset on Chromebook or commit CSVs to Git?**
   Chromebook Linux storage is limited, and GitHub hosts source code—not bulk synthetic data. Committing the deterministic generator script lets anyone reproduce the exact dataset locally.

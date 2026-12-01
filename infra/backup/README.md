# Backup & Recovery Runbook — Windows 4 (Rei)

**Owner / Laptop:** Rei — **Windows 4 (Rei)**  
**Role:** PostgreSQL Replica B & Backup/Recovery  
**Current Milestone:** **Gate 0** (local small-database backup/restore exercise)

> **Scope guardrails (`AGENTS.md`):**
> - This exercise uses **disposable local practice databases only** (`rei_backup_practice_*`) on `localhost:5432`.
> - `practice_seed.sql` is **NOT** the approved shared project schema (wait for Gate 1 team review and Michell's Alembic migrations).
> - **Never commit** `.dump`, `.backup`, `.sql` dump outputs, `pgdata/`, or `.env` files to GitHub. Always write dumps to a folder **outside** the repository (e.g., `$env:TEMP\pg_backup_practice`).
> - Do **not** alter the primary DB (Windows 3 — Michell), open Windows Firewall rules, or enable LAN/logical replication until **Gate 4**.

---

## 1. Prerequisites (Windows 4)

Verified on PostgreSQL **18.x stable** (`C:\Program Files\PostgreSQL\18\bin`):
- `postgresql-x64-18` Windows service running (`localhost:5432`)
- Local `postgres` password verified via `scram-sha-256`

To avoid typing the full binary path in your current PowerShell session:

```powershell
$env:PATH = "C:\Program Files\PostgreSQL\18\bin;$env:PATH"
psql --version
pg_dump --version
pg_restore --version
```

---

## 2. Option A — Run the Automated Verification Drill

From the repository root (`distributed-dbms-optimization`):

```powershell
.\infra\backup\verify_backup_restore.ps1
```

What this script does safely:
1. Prompts securely for your local `postgres` password (held in memory for this run only; never saved to disk or history).
2. Creates clean disposable databases (`rei_backup_practice_src`, `rei_backup_practice_restore_custom`, `rei_backup_practice_restore_sql`).
3. Loads `infra/backup/practice_seed.sql` (5 synthetic items, 4 synthetic orders, PK/FK + `CHECK` constraints).
4. Exports two backups outside Git in `$env:TEMP\pg_backup_practice\`:
   - `rei_practice.dump` via `pg_dump -Fc` (compressed custom archive)
   - `rei_practice.sql` via `pg_dump -Fp` (plain SQL script)
5. Restores each backup into its own clean database (`pg_restore` and `psql`).
6. Verifies matching row counts (`5` items, `4` orders), monetary sum (`1095.00`), `0` orphaned foreign keys, and **exact matching representative row values** (`order_code`, `sku`, `item_name`, `quantity`, `total_php`) across source and both restored databases.

When finished inspecting the databases, clean up both the practice databases and temp dump folder:

```powershell
.\infra\backup\verify_backup_restore.ps1 -Cleanup
```

---

## 3. Option B — Manual Step-by-Step Commands (Demo / Learning)

Run these commands in PowerShell (from the repository root) after adding PostgreSQL `bin` to `$env:PATH` above:

### Step 1: Create the source practice DB and load the small fixture
```powershell
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_src WITH (FORCE);"
psql -U postgres -h localhost -p 5432 -d postgres -c "CREATE DATABASE rei_backup_practice_src;"
psql -U postgres -h localhost -p 5432 -d rei_backup_practice_src -v ON_ERROR_STOP=1 -f .\infra\backup\practice_seed.sql
```
*Expected output:* `practice_menu_items` = `5` rows, `practice_orders` = `4` rows, `sum_total_php` = `1095.00`.

### Step 2: Back up the database OUTSIDE the Git repository
```powershell
$backupDir = Join-Path $env:TEMP "pg_backup_practice"
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null

# Custom archive format (recommended for pg_restore: compressed, selective/parallel restore)
pg_dump -U postgres -h localhost -p 5432 -Fc --no-owner --no-privileges -f "$backupDir\rei_practice.dump" rei_backup_practice_src

# Plain SQL format (human-readable SQL, restored with psql)
pg_dump -U postgres -h localhost -p 5432 -Fp --no-owner --no-privileges -f "$backupDir\rei_practice.sql" rei_backup_practice_src

Get-ChildItem $backupDir | Select-Object Name, Length, LastWriteTime
```

### Step 3: Restore into clean databases
```powershell
# 3a. Restore custom archive with pg_restore
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_restore_custom WITH (FORCE);"
psql -U postgres -h localhost -p 5432 -d postgres -c "CREATE DATABASE rei_backup_practice_restore_custom;"
pg_restore -U postgres -h localhost -p 5432 -d rei_backup_practice_restore_custom --exit-on-error --single-transaction --no-owner --no-privileges "$backupDir\rei_practice.dump"

# 3b. Restore plain SQL with psql
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_restore_sql WITH (FORCE);"
psql -U postgres -h localhost -p 5432 -d postgres -c "CREATE DATABASE rei_backup_practice_restore_sql;"
psql -U postgres -h localhost -p 5432 -d rei_backup_practice_restore_sql -v ON_ERROR_STOP=1 -f "$backupDir\rei_practice.sql"
```

### Step 4: Verify row counts, totals, FK integrity, and representative values
Run against each restored database (`rei_backup_practice_restore_custom` and `rei_backup_practice_restore_sql`):
```powershell
$verifyCountsSql = @"
SELECT
    (SELECT COUNT(*) FROM practice_menu_items) AS menu_items,
    (SELECT COUNT(*) FROM practice_orders) AS orders,
    (SELECT SUM(total_php) FROM practice_orders) AS sum_total_php,
    (SELECT COUNT(*) FROM practice_orders o LEFT JOIN practice_menu_items m ON m.item_id = o.item_id WHERE m.item_id IS NULL) AS orphan_fks;
"@

$verifyRowsSql = @"
SELECT o.order_code, m.sku, m.item_name, o.quantity, o.total_php
FROM practice_orders o
JOIN practice_menu_items m ON m.item_id = o.item_id
ORDER BY o.order_code;
"@

psql -U postgres -h localhost -p 5432 -d rei_backup_practice_restore_custom -c $verifyCountsSql -c $verifyRowsSql
psql -U postgres -h localhost -p 5432 -d rei_backup_practice_restore_sql -c $verifyCountsSql -c $verifyRowsSql
```
*Expected output for both:*
- Counts & integrity: `menu_items = 5`, `orders = 4`, `sum_total_php = 1095.00`, `orphan_fks = 0`.
- Representative rows:
  - `PRAC-ORD-1001 | PRAC-DRK-001 | Synthetic Espresso | 2 | 220.00`
  - `PRAC-ORD-1002 | PRAC-DRK-002 | Synthetic Iced Oat Latte | 1 | 165.00`
  - `PRAC-ORD-1003 | PRAC-PST-001 | Synthetic Butter Croissant | 3 | 360.00`
  - `PRAC-ORD-1004 | PRAC-DRK-003 | Synthetic Matcha Latte | 2 | 350.00`

### Step 5: Clean up local practice artifacts
```powershell
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_src WITH (FORCE);"
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_restore_custom WITH (FORCE);"
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_restore_sql WITH (FORCE);"
Remove-Item -Path (Join-Path $env:TEMP "pg_backup_practice") -Recurse -Force -ErrorAction SilentlyContinue
```

---

## 4. Backup & Git Exclusions (Mandatory Public-Repo Policy)

Because `distributed-dbms-optimization` is a **public GitHub repository**, commit only small reproducible scripts, documentation, and tiny non-sensitive fixtures. **Never commit or upload:**

| Excluded Artifact | Why It Must Stay Out of Git | Where It Belongs Instead |
| --- | --- | --- |
| `*.dump`, `*.backup`, bulk `*.sql` dumps | Binary/large exported data bloats Git history and violates the "GitHub hosts code, not the database" rule | Local temp/backup folder outside the repo (e.g., `$env:TEMP\pg_backup_practice` or local drive) |
| PostgreSQL data directory (`pgdata/`, `C:\Program Files\PostgreSQL\18\data\`) | Live cluster storage, WAL, and server configs contain machine-specific state and cannot be safely copied via Git | Local PostgreSQL installation only |
| `.env`, `pgpass.conf`, passwords, tokens, keys | Public visibility exposes secrets permanently in Git history | Local environment variables / interactive prompts only (`.env.example` placeholders in Git) |
| Bulk generated CSVs / raw datasets | Too large for Git review and unnecessary when generator scripts are reproducible | Generated locally on roomy storage (Windows 3 / approved staging) |

**Staging rule:** Always inspect `git status` and stage files explicitly (`git add infra/backup/<file>`). Do **not** run `git add .`, especially if `.gitignore` has not yet been merged on `main`. Note also that `verify_backup_restore.ps1` actively rejects any `-OutputDir` located inside the Git repository.

---

## 5. Troubleshooting (Windows)

| Symptom | Likely Cause | Fix |
| --- | --- | --- |
| `psql` / `pg_dump` is not recognized | PostgreSQL `bin` not in `PATH` | Run `$env:PATH = "C:\Program Files\PostgreSQL\18\bin;$env:PATH"` or call `"C:\Program Files\PostgreSQL\18\bin\psql.exe"`. |
| `fe_sendauth: no password supplied` or auth failed | Password missing/wrong under `scram-sha-256` | Enter your local `postgres` password interactively; never leave `trust` enabled in `pg_hba.conf`. |
| `Cannot open postgresql-x64-18 service` on restart | PowerShell not elevated | Open **PowerShell as Administrator** or restart `postgresql-x64-18` via `services.msc`. |
| `database "..." is being accessed by other users` | Another `psql`/pgAdmin tab is connected | Close idle tabs or use `DROP DATABASE IF EXISTS <db> WITH (FORCE);`. |
| Dump file accidentally created inside repo | Wrong `-f` output path | Check `git status`, delete the `.dump`/`.sql` file from the repo, and never run `git add .`. |

---

## 6. Planned Gate 4–5 Scope — Replica B & Recovery Limits

See [REPLICA_B_PLAN.md](./REPLICA_B_PLAN.md) for the full Gate 4–5 preparation plan, including:
- Logical publications, subscriptions, lag, eventual consistency, DDL limitations, and sequence behavior
- Read-only application role expectations on Replica B
- Explicit Gate 4 prerequisites with **Michell (Windows 3 — Primary)** and **Diane (MacBook M2 — Replica A / HAProxy / LAN)**
- Gate 5 backup/recovery and manual failover rehearsal rules
- Official PostgreSQL 18 backup and logical-replication documentation links

### Quick Summary of Recovery Limits
- **Snapshot RPO:** `pg_dump` exports a consistent transactional snapshot at dump start (via MVCC); changes committed afterward are not in that dump (continuous PITR requires `pg_basebackup` + WAL archiving).
- **Database-only scope:** `pg_dump` does not export cluster-wide roles or tablespaces (`pg_dumpall --globals-only`, kept local outside Git).
- **Logical-replication limits:** DDL and sequence values are not automatically replicated, and long-disconnected subscribers cause WAL retention on the primary's replication slot.

---

## 7. Professor Q&A Prep

1. **Why use `pg_dump -Fc` (custom archive) instead of only plain SQL (`.sql`)?**  
   Custom format is compressed by default, supports selective object restoration, allows parallel restore (`pg_restore -j`), and integrates cleanly with `pg_restore --single-transaction --exit-on-error`.
2. **How does `pg_dump` stay consistent if someone writes to the database while a backup is running?**  
   `pg_dump` runs inside a `REPEATABLE READ` (snapshot-isolated) transaction using PostgreSQL MVCC, so it reads a consistent snapshot as of the moment the dump began without blocking concurrent reads or writes.
3. **Why use `--single-transaction` and `--exit-on-error` (or `ON_ERROR_STOP=1`) when restoring?**  
   Without them, a partial failure can leave a half-restored, inconsistent database. Together they ensure the restore either succeeds completely or rolls back cleanly on the first error.
4. **Why verify representative row values, foreign keys, and monetary totals in addition to raw row counts?**  
   Row counts alone can hide truncated/corrupted columns or broken constraints. Checking representative joined rows (`order_code`, `sku`, `item_name`, `quantity`, `total_php`), `SUM(total_php)`, and confirming `0` orphaned FKs proves both data fidelity and relational integrity survived the restore.
5. **Why can't we rely solely on Replica B as our "backup"?**  
   Replication copies logical changes—including an accidental `DELETE` or `TRUNCATE`—within seconds. Replication improves read scalability and availability, whereas versioned `pg_dump` snapshots protect against human error and accidental data deletion.

---

## 8. Official References (PostgreSQL 18)

- https://www.postgresql.org/docs/18/backup.html
- https://www.postgresql.org/docs/18/logical-replication.html
- https://www.postgresql.org/docs/18/logical-replication-restrictions.html

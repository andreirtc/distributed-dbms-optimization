# Backup & Recovery Runbook — Windows 4 (Rei)

**Owner / Laptop:** Rei — **Windows 4 (Rei)**  
**Role:** PostgreSQL Replica B & Backup/Recovery  
**Current Milestone:** **Gate 0** (local small-database backup/restore exercise)

> **Scope guardrails (`AGENTS.md`):**
> - This exercise uses **disposable local practice databases only** (`rei_backup_practice_*`) on `localhost:5432`.
> - `practice_seed.sql` is **NOT** the approved shared project schema (wait for Gate 1 team review and Michell's Alembic migrations).
> - **Never commit** `.dump`, `.backup`, `.sql` dump outputs, `pgdata/`, or `.env` files to GitHub. Always write dumps to a folder **outside** the repository (e.g., `$env:TEMP\pg_backup_practice`).
> - Do **not** alter the primary DB (Windows 3 — Michell), open Windows Firewall rules, or enable LAN/logical replication until **Gate 4**.

> **Real `coffee_db` backups (Gate 3 step 6, Gate 5 step 3 / Act 5B):** use [`COFFEE_DB_BACKUP_RUNBOOK.md`](COFFEE_DB_BACKUP_RUNBOOK.md) and `coffee_db_backup_restore.ps1`. The drill below only works on the tiny `rei_backup_practice_*` databases.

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
# First run (when no rei_backup_practice_* databases exist yet):
.\infra\backup\verify_backup_restore.ps1

# Re-run when practice databases already exist (explicitly drops & recreates them):
.\infra\backup\verify_backup_restore.ps1 -Reset
```

> **Rerun safety guard:** If **any** `rei_backup_practice_*` database already exists and you omit `-Reset`, the script stops immediately with a clear error message and **drops nothing**. Pass `-Reset` explicitly when you want to drop and recreate the practice databases.

What this script does safely:
1. Enforces pre-flight guards: lowercase `rei_backup_practice_*` names (case-sensitive), three distinct database names, `localhost`-only target (blocks `PGHOSTADDR` and `PGSERVICE`), output folder strictly outside Git, and refuses to run if `pg_subscription` has any rows unless `-AllowOnReplica` is passed.
2. Prompts securely for your local `postgres` password (held in memory for this run only; never saved to disk or history).
3. Creates `rei_backup_practice_src` plus clean restore databases (`rei_backup_practice_restore_custom`, `rei_backup_practice_restore_sql`) using `TEMPLATE template0`.
4. Loads `infra/backup/practice_seed.sql` (5 synthetic items, 4 synthetic orders, PK/FK + `CHECK` constraints).
5. Exports two backups outside Git in `$env:TEMP\pg_backup_practice\`:
   - `rei_practice.dump` via `pg_dump -Fc` (compressed custom archive)
   - `rei_practice.sql` via `pg_dump -Fp` (plain SQL script)
6. Restores each backup **atomically** into its own clean database (`pg_restore --exit-on-error --single-transaction` and `psql -v ON_ERROR_STOP=1 --single-transaction`).
7. Verifies exact parity across source and both restored databases:
   - Row counts (`5` items, `4` orders), monetary sum (`1095.00`), and `0` orphaned foreign keys
   - Whole-table MD5 hashes across **every column** (`practice_menu_items` and `practice_orders`)
   - Exact `pg_constraint` definitions (PK, FK, `UNIQUE`, `CHECK`) so a missing constraint is caught immediately
   - Representative joined row values (`order_code`, `sku`, `item_name`, `quantity`, `total_php`)

When finished inspecting the databases, clean up the practice databases and temporary dump files (`-Cleanup` deletes **only** `rei_practice.dump` and `rei_practice.sql`, then removes the output folder **only if it is empty**):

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

### Step 3: Restore atomically into clean `template0` databases
```powershell
# 3a. Restore custom archive with pg_restore
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_restore_custom WITH (FORCE);"
psql -U postgres -h localhost -p 5432 -d postgres -c "CREATE DATABASE rei_backup_practice_restore_custom TEMPLATE template0;"
pg_restore -U postgres -h localhost -p 5432 -d rei_backup_practice_restore_custom --exit-on-error --single-transaction --no-owner --no-privileges "$backupDir\rei_practice.dump"

# 3b. Restore plain SQL atomically with psql (--single-transaction + ON_ERROR_STOP=1)
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_restore_sql WITH (FORCE);"
psql -U postgres -h localhost -p 5432 -d postgres -c "CREATE DATABASE rei_backup_practice_restore_sql TEMPLATE template0;"
psql -U postgres -h localhost -p 5432 -d rei_backup_practice_restore_sql -v ON_ERROR_STOP=1 --single-transaction -f "$backupDir\rei_practice.sql"
```

### Step 4: Verify row counts, whole-table MD5 hashes, `pg_constraint` definitions, and representative values
Run against source (`rei_backup_practice_src`) and each restored database (`rei_backup_practice_restore_custom` and `rei_backup_practice_restore_sql`):
```powershell
$verifyCountsAndHashesSql = @"
SELECT
    (SELECT COUNT(*) FROM practice_menu_items) AS menu_items,
    (SELECT COUNT(*) FROM practice_orders) AS orders,
    (SELECT SUM(total_php) FROM practice_orders) AS sum_total_php,
    (SELECT COUNT(*) FROM practice_orders o LEFT JOIN practice_menu_items m ON m.item_id = o.item_id WHERE m.item_id IS NULL) AS orphan_fks,
    (SELECT md5(string_agg(t::text, '|' ORDER BY item_id)) FROM practice_menu_items t) AS menu_items_md5,
    (SELECT md5(string_agg(t::text, '|' ORDER BY order_id)) FROM practice_orders t) AS orders_md5;
"@

$verifyConstraintsSql = @"
SELECT conname, pg_get_constraintdef(oid)
FROM pg_constraint
WHERE conrelid IN ('practice_orders'::regclass, 'practice_menu_items'::regclass)
ORDER BY 1;
"@

$verifyRowsSql = @"
SELECT o.order_code, m.sku, m.item_name, o.quantity, o.total_php
FROM practice_orders o
JOIN practice_menu_items m ON m.item_id = o.item_id
ORDER BY o.order_code;
"@

foreach ($db in @("rei_backup_practice_src", "rei_backup_practice_restore_custom", "rei_backup_practice_restore_sql")) {
    Write-Host "=== $db ==="
    psql -U postgres -h localhost -p 5432 -d $db -c $verifyCountsAndHashesSql -c $verifyConstraintsSql -c $verifyRowsSql
}
```
*Expected output for all three databases:*
- Counts & integrity: `menu_items = 5`, `orders = 4`, `sum_total_php = 1095.00`, `orphan_fks = 0`, and identical `menu_items_md5` / `orders_md5` values.
- Constraints: identical `pg_constraint` rows (all PK, FK, `UNIQUE`, and `CHECK` definitions present).
- Representative rows:
  - `PRAC-ORD-1001 | PRAC-DRK-001 | Synthetic Espresso | 2 | 220.00`
  - `PRAC-ORD-1002 | PRAC-DRK-002 | Synthetic Iced Oat Latte | 1 | 165.00`
  - `PRAC-ORD-1003 | PRAC-PST-001 | Synthetic Butter Croissant | 3 | 360.00`
  - `PRAC-ORD-1004 | PRAC-DRK-003 | Synthetic Matcha Latte | 2 | 350.00`

### Step 5: Clean up local practice artifacts safely
```powershell
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_src WITH (FORCE);"
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_restore_custom WITH (FORCE);"
psql -U postgres -h localhost -p 5432 -d postgres -c "DROP DATABASE IF EXISTS rei_backup_practice_restore_sql WITH (FORCE);"

$backupDir = Join-Path $env:TEMP "pg_backup_practice"
Remove-Item -LiteralPath "$backupDir\rei_practice.dump", "$backupDir\rei_practice.sql" -Force -ErrorAction SilentlyContinue
if ((Test-Path -LiteralPath $backupDir) -and (@(Get-ChildItem -LiteralPath $backupDir -Force)).Count -eq 0) {
    Remove-Item -LiteralPath $backupDir
}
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

**Staging rule:** Always inspect `git status` and stage files explicitly (`git add infra/backup/<file>`). Do **not** run `git add .`. As defense-in-depth, `infra/backup/.gitignore` ignores `*.dump`, `*.backup`, and `*.sql` (while explicitly keeping `!practice_seed.sql`), and `verify_backup_restore.ps1` actively rejects any `-OutputDir` located inside the Git repository.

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
   Custom format is compressed by default and supports selective object restoration. With `pg_restore`, you can choose **either** parallel restore (`-j N`, faster for large databases) **or** atomic single-transaction restore (`--single-transaction --exit-on-error`)—note that `pg_restore` does **not** allow `-j` and `--single-transaction` together.
2. **How does `pg_dump` stay consistent if someone writes to the database while a backup is running?**  
   `pg_dump` runs inside a `REPEATABLE READ` (snapshot-isolated) transaction using PostgreSQL MVCC, so it reads a consistent snapshot as of the moment the dump began without blocking concurrent reads or writes.
3. **Why combine `--single-transaction` with `--exit-on-error` (in `pg_restore`) or `-v ON_ERROR_STOP=1` (in `psql`) when restoring?**  
   `ON_ERROR_STOP=1` (and `--exit-on-error`) by itself only stops execution on the first error—it does **not** roll back statements that already ran, which can leave a half-restored database. Adding `--single-transaction` wraps the entire restore in one transaction so any error rolls back all prior statements cleanly.
4. **Why verify whole-table MD5 hashes, `pg_constraint` definitions, and representative values in addition to raw row counts?**  
   Row counts and orphan-FK queries alone can miss corrupted non-key columns or a missing `FOREIGN KEY`/`CHECK` constraint definition. Comparing `pg_constraint` definitions proves every constraint was recreated, whole-table MD5 hashes verify every column of every row, and representative rows confirm human-readable data fidelity.
5. **Why can't we rely solely on Replica B as our "backup"?**  
   Replication copies logical changes—including an accidental `DELETE` or `TRUNCATE`—within seconds. Replication improves read scalability and availability, whereas versioned `pg_dump` snapshots protect against human error and accidental data deletion.

---

## 8. Official References (PostgreSQL 18)

- https://www.postgresql.org/docs/18/backup.html
- https://www.postgresql.org/docs/18/logical-replication.html
- https://www.postgresql.org/docs/18/logical-replication-restrictions.html

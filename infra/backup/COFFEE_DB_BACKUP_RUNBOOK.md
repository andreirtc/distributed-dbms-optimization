# coffee_db backup and restore runbook (Rei, Windows 4)

For Issue #22 **Gate 3 step 6** (time a real `pg_dump -Fc` / `pg_restore` at 1M scale) and **Gate 5 step 3 / Act 5B** (restore a real snapshot into a scratch database and prove it is complete).

The older `verify_backup_restore.ps1` in this folder is a practice drill on tiny `rei_backup_practice_*` databases. This runbook is for the real `coffee_db`.

| File | What it does |
|---|---|
| `coffee_db_backup_restore.ps1` | Fingerprint source, `pg_dump -Fc`, fingerprint again, restore into `coffee_db_restore_*` with `pg_restore -j N`, compare, run `verify_integrity.sql`, print timings and save a report. |
| `coffee_db_fingerprint.sql` | Read-only. Per table: exact row count, a hash of every column of every row, index definitions, constraint definitions; plus sequences and the alembic revision. Two databases with the same output hold the same data and schema. |

## Which copy to back up

| Source | Who runs it | Use |
|---|---|---|
| **Primary** `coffee_db` on Windows 3 | Michell runs the script on his laptop (source = his local DB), or Rei dumps it over the LAN | **Authoritative backup.** Has all 7 tables, including `user_sessions`. |
| Replica B `coffee_db` on Windows 4 | Rei | Convenience copy for practice and Act 5B. Has the 6 replicated tables; `user_sessions` is empty on a replica. The script warns about this. |

Dumping over the LAN needs Michell's `pg_hba.conf` to allow `postgres` from Rei's IP only. If he would rather not, he runs the script himself and copies the `.dump` file to Windows 4; Rei then restores it with `-DumpFile`.

**When:** not while JC or Ralph are recording Act 2/3 timings. `pg_dump` does not block reads or writes, but it reads the whole database and would slow their numbers.

## Run it

PowerShell 7 or Windows PowerShell 5.1, from the repo root. Have about the database size free on the dump drive (the script checks).

```powershell
# 1. Practice: dry run (changes nothing)
.\infra\backup\coffee_db_backup_restore.ps1 -DryRun

# 2a. Dump THIS laptop's coffee_db and restore it into coffee_db_restore_check
.\infra\backup\coffee_db_backup_restore.ps1 -Jobs 4

# 2b. Dump the primary over the LAN (Michell's IP on the day), restore on this laptop
.\infra\backup\coffee_db_backup_restore.ps1 -SourceHost <MICHELL_LAN_IP> -Jobs 4

# 2c. Restore a dump file you were given (no pg_dump; integrity checks only)
.\infra\backup\coffee_db_backup_restore.ps1 -DumpFile D:\backups\coffee_db_20261219.dump

# Keep the restored copy open for the camera (Act 5B), then drop it later with -Reset on the next run
.\infra\backup\coffee_db_backup_restore.ps1 -Jobs 4 -KeepRestore
```

It asks for passwords with hidden input (or reads `COFFEE_BACKUP_LOCAL_PASSWORD` / `COFFEE_BACKUP_SOURCE_PASSWORD`). Dumps go to `%TEMP%\coffee_db_backups\` unless you pass `-OutputDir`; the script refuses a folder inside the repo.

### Expected output (end of a real run)

This is a real run on PostgreSQL 18.7, 4 CPU cores, 1M orders loaded with `--stage 1m` and Migration #2 applied. Your laptop's times will differ; record your own.

```
coffee_db backup/restore check  2026-12-18 19:34:48 +00:00  RESULT: PASS
source           : 127.0.0.1:5432/coffee_big (738.7 MB)
dump file        : /tmp/bk/coffee_big_20261218_193412.dump (145.2 MB)
pg_dump -Fc time : 11.1 s (00:11)
pg_restore -j 1  : 13.1 s (00:13)        <- with -Jobs 4: 8.1 s
restored database: 127.0.0.1:5432/coffee_db_restore_big (706.2 MB)
source changed during dump: False
row counts in the restored copy (total 3,000,553):
  order_items         1,950,064
  pickup_orders       1,000,003
  users                  50,002
  ...
checks:
  PASS same alembic / constraints / content / indexes / rows
  PASS verify_integrity.sql (all 6 checks 0 violations)
  PASS no publication/subscription in copy (0 found)
PASS: the dump restores to an identical, consistent coffee_db (same rows, same content, same schema).
```

The report is also saved as `coffee_db_backup_report_<time>.txt` next to the dump. Paste it into Issue #22 as the Gate 3 step 6 evidence.

If the primary is being written to while the dump runs, you get `WARN the source changed while the dump ran`. The dump is still one consistent snapshot, but rows can't be compared with a "before" count, so the script checks schema, indexes, constraints and integrity only. For an exact match, run it when nobody is writing.

## What the script does, step by step (manual equivalent)

Run these yourself once so you can explain them:

```powershell
$env:PATH = "C:\Program Files\PostgreSQL\18\bin;$env:PATH"
# fingerprint the source
psql -U postgres -h 127.0.0.1 -d coffee_db -X -q -At -F "|" -f infra\backup\coffee_db_fingerprint.sql > $env:TEMP\fp_source.txt
# backup: custom-format archive (compressed, one consistent snapshot)
pg_dump -U postgres -h 127.0.0.1 -d coffee_db -Fc -f $env:TEMP\coffee_db.dump
# restore into a clean scratch database, 4 parallel workers
psql -U postgres -h 127.0.0.1 -d postgres -c "CREATE DATABASE coffee_db_restore_check TEMPLATE template0"
pg_restore -U postgres -h 127.0.0.1 -d coffee_db_restore_check -j 4 --exit-on-error --no-owner --no-privileges --no-publications --no-subscriptions $env:TEMP\coffee_db.dump
# prove it
psql -U postgres -h 127.0.0.1 -d coffee_db_restore_check -X -q -At -F "|" -f infra\backup\coffee_db_fingerprint.sql > $env:TEMP\fp_restore.txt
Compare-Object (Get-Content $env:TEMP\fp_source.txt) (Get-Content $env:TEMP\fp_restore.txt)   # no output = identical
psql -U postgres -h 127.0.0.1 -d coffee_db_restore_check -f schema\scripts\verify_integrity.sql   # all 0
```

Why each flag:
- `-Fc`: compressed custom archive. Restored with `pg_restore`, which can restore in parallel (`-j`) and pick single tables. Plain SQL (`-Fp`) can only be replayed start to finish by `psql`.
- `-j 4`: four workers load tables and build indexes at the same time. It can't be combined with `--single-transaction`, so the script uses `--exit-on-error` and a scratch database instead: if anything fails, the scratch DB is simply dropped.
- `--no-owner --no-privileges`: Replica B has no `coffee_app` or `replicator` role, so the copy is owned by `postgres`. A real recovery onto the primary would run `setup_roles.sql` afterwards.
- `--no-publications --no-subscriptions`: a restored copy must never start publishing or subscribing. A dump of a replica taken as `postgres` does contain its subscription (checked: 1 entry).
- `TEMPLATE template0`: start from a database with nothing added to it.

## Safety rules

- The only database the script drops or creates is the scratch one, named `coffee_db_restore_*`, on this laptop. It refuses any other name and refuses to drop it without `-Reset`.
- Everything it does to the source is read-only (`pg_dump` and SELECTs).
- Dumps contain password hashes and session tokens. Keep them out of Git (`infra/backup/.gitignore` ignores `*.dump`), off shared drives, and delete them after the defense.
- Restoring a 3M-row copy on Windows 4 also uses Replica B's disk and CPU. Don't run it during Act 4 or Act 5A recording.

## Professor Q&A

1. **Why not trust exit code 0?** It only means the tool finished. The fingerprint proves every row, every column, every index and every constraint came back, and `verify_integrity.sql` proves totals and foreign keys still agree.
2. **Is a dump taken during writes consistent?** Yes. `pg_dump` runs in one repeatable-read snapshot, so the dump shows the database at one instant even while orders are being placed.
3. **Why back up the primary and not a replica?** Logical replication doesn't copy `user_sessions` or sequences, so only the primary has everything. A replica dump is a convenience copy.
4. **Is a replica a backup?** No. A mistaken `DELETE` on the primary is replicated to both replicas within a second. A dump is a copy from a point in time you can go back to.
5. **Why is the dump smaller than the database?** `-Fc` compresses table data and stores indexes as `CREATE INDEX` statements, not as index pages. That's also why restore takes longer than copying: indexes are rebuilt.

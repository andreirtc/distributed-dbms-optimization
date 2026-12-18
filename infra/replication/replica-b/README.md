# Replica B (Windows 4, Rei): Gate 4 setup and checks

Makes this laptop a read-only logical replica of Michell's primary (subscription `sub_replica_b` on publication `coffee_pub`), migrated to Migration #2 (`20261218_0002`), so Diane's HAProxy can send half the reads to it (Act 4) and Rei can stop it on camera (Act 5A).

| File | Run on | What it does |
|---|---|---|
| `setup_replica_b.ps1` | Windows 4 (Rei) | Migrates this node, creates the replica roles, creates the subscription, waits for the initial copy, then runs the check below |
| `verify_replica_b.sql` | Windows 4 (Rei) | Read-only. 6 `PASS`/`FAIL` checks plus row counts |
| `verify_primary_side.sql` | Windows 3 (Michell) | Read-only. 4 `PASS`/`FAIL` checks: settings, publication contents, slot, `streaming` and lag |

## Before you start (the primary must be ready)

Michell has done all of this on Windows 3. `verify_primary_side.sql` checks the first two:
1. `wal_level = logical` (needs a restart) and `max_slot_wal_keep_size` set to a limit (not `-1`), so a stopped replica cannot fill his disk with WAL.
2. Publication `coffee_pub` = exactly `users, branches, products, branch_stock, pickup_orders, order_items` (not `user_sessions`, not `alembic_version`):
   `CREATE PUBLICATION coffee_pub FOR TABLE users, branches, products, branch_stock, pickup_orders, order_items;`
3. `replicator` has a password (`\password replicator` in psql) and `pg_hba.conf` has a line like `host coffee_db replicator <LAN subnet>/24 scram-sha-256`, then `pg_ctl reload`. Windows Firewall allows TCP 5432 from the private LAN only.
4. The Gate 3 data and indexes are on the primary. The initial copy transfers all of it, so it takes a few minutes for about 3 million rows. Do it well before recording.

## On Windows 4

1. PostgreSQL 18.x, a **fresh empty** `coffee_db` (the initial copy needs empty tables):
   ```powershell
   & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -U postgres -d postgres -c "DROP DATABASE IF EXISTS coffee_db WITH (FORCE);" -c "CREATE DATABASE coffee_db;"
   ```
   Keep the `rei_backup_practice_*` databases as they are.
2. `listen_addresses` set to this laptop's LAN address (or `*` with the firewall rule), service restarted, and inbound TCP 5432 allowed from the private LAN subnet only.
3. `schema\.venv` created as in `schema\README.md` (needs `alembic` and `psycopg`).
4. Run the script from the repo root, using the primary's LAN IP:
   ```powershell
   .\infra\replication\replica-b\setup_replica_b.ps1 -PrimaryHost <MICHELL_LAN_IP>
   ```
   It asks for two hidden passwords: the local `postgres` password, and the `replicator` password (from Michell). Use `-DryRun` to see the plan first. If it stops, fix the reason it prints and run it again (re-running is safe; if the subscription already exists it just waits and verifies).
5. Set the two replica role passwords inside psql (`\password coffee_readonly`, `\password jc_monitor`) and hand them to Menard and JC privately. Never put passwords in Git, a command line or a chat that is saved.
6. Ask Michell to run `verify_primary_side.sql` and compare its row counts with the ones printed by `verify_replica_b.sql`. They match once lag is 0 and no writes are in flight.

## Act 5A: stop and restart Replica B

`Stop-Service postgresql-x64-18` on Windows 4. The primary's slot goes inactive, so `verify_primary_side.sql` fails check 3 (expected while you are stopped), and HAProxy should send all reads to Replica A. `Start-Service postgresql-x64-18` and the subscription catches up by itself: rerun both check scripts to confirm. Agree with Diane and Menard first on how quickly HAProxy notices and which errors to expect; a few failed requests right at the stop are normal.

## Things that go wrong

- **Step 4 of the script cannot log in to the primary:** wrong IP, firewall, `pg_hba.conf` not reloaded, or a wrong `replicator` password.
- **Initial copy never reaches 6/6:** the tables were not empty or the schema differs (Migration #2 on one side only). Look at the PostgreSQL log on both laptops and at `pg_stat_subscription`.
- **Never write to this node** with any account. A row inserted here can collide with a replicated one and stop the apply worker.
- **After a rehearsal, drop the subscription before changing the `replicator` password or shutting the primary down:** `DROP SUBSCRIPTION sub_replica_b;` also removes the slot on the primary. If it cannot reach the primary, use `ALTER SUBSCRIPTION sub_replica_b DISABLE;` then `ALTER SUBSCRIPTION sub_replica_b SET (slot_name = NONE);` then `DROP SUBSCRIPTION sub_replica_b;` and ask Michell to run `SELECT pg_drop_replication_slot('sub_replica_b');`.
- Keep the read-only setting on the **roles** (as `setup_roles.sql` does), not on the whole database, so the replication apply worker is not affected.
- The replicator password is written into `CREATE SUBSCRIPTION` (PostgreSQL requires that). It is sent over stdin and is not logged unless `log_statement` is set to `ddl` or `all` on Windows 4; leave it at the default.

## What was tested

Rehearsed on Linux with PostgreSQL 18.7 (a primary on one port and a replica on another, SCRAM login for `replicator`, 100,000 orders): the script run under PowerShell 7.4 end to end (including a wrong password, a password with spaces, quotes and a backslash, a re-run, a non-empty target, and a dry run), live inserts replicating, the Act 5A stop and restart with catch-up, and both check scripts including their failure cases. **Not tested:** Windows PowerShell 5.1, a real Windows service restart, and the real LAN. Do a dry run on Windows 4 before recording.

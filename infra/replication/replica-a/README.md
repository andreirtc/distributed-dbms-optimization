# Replica A (macOS Apple Silicon) — Gate 4 Runbook

**Owner:** Diane (`MacBook M2 (Diane)`)  
**Role:** Logical Replication Subscriber (`sub_replica_a`) + HAProxy host (see [`../../haproxy/README.md`](../../haproxy/README.md))

## Prerequisites (Wait Until Gate 4 Starts)
- Offline router LAN verified (all laptops connected with internet unplugged; AP/client isolation OFF).
- Your LAN IP recorded via `ipconfig getifaddr en0`.
- `Windows 3 (Michell)` Primary ready with `wal_level = logical`, `replicator` role password set, and 6-table `PUBLICATION coffee_pub` created.
- `/opt/homebrew/var/postgresql@18/postgresql.conf` updated with `listen_addresses = 'localhost,<DIANE_LAN_IP>'`, `pg_hba.conf` scoped to team `/32` IPs with `scram-sha-256`, and `brew services restart postgresql@18` run.

## 1. Dry-Run First (Safe — Zero Changes)
```bash
bash infra/replication/replica-a/setup_replica_a.sh --primary-host <MICHELL_LAN_IP> --dry-run
```

## 2. Run Setup & Verify Replica A
```bash
# Ensure schema/.venv exists with Alembic dependencies (one-time)
python3 -m venv schema/.venv
schema/.venv/bin/python -m pip install -r schema/requirements.txt

# Run full Replica A setup (prompts silently for replicator password)
bash infra/replication/replica-a/setup_replica_a.sh --primary-host <MICHELL_LAN_IP>
```

## 3. Set Read-Only & Monitoring Role Passwords (SCRAM-SHA-256)
```bash
/opt/homebrew/opt/postgresql@18/bin/psql -h localhost -p 5432 -d coffee_db
```
Inside `coffee_db=#`:
```sql
\password coffee_readonly
\password jc_monitor
\q
```

## 4. Re-Run Read-Only Health Check Anytime
```bash
/opt/homebrew/opt/postgresql@18/bin/psql -v ON_ERROR_STOP=1 -h localhost -p 5432 -d coffee_db \
  -f infra/replication/replica-a/verify_replica_a.sql
```

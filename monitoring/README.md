# DBMS Performance & Distributed Monitoring Plan (Windows 2 — JC)

> **Owner:** JC (`@johncarloesquillo13-hash`) — **Windows 2 (JC)**  
> **Scope:** Gate 1 plan for Gate 3 SQL/API observability and Gate 4 distributed node/replication monitoring (aligned with Option B Revision `20261207_0001` & [PR #11](https://github.com/andreirtc/distributed-dbms-optimization/pull/11)).  
> **Rule (`AGENTS.md` Rule 7 & 11):** Zero fake metrics, zero `sleep()` delays, and no bulk dataset or full team DB copy stored on Windows 2.

---

## 1. Design Principles & Primary Node Prerequisites

1. **Evidence-only dashboard:** Every chart and table reads from saved real measurements (`EXPLAIN (ANALYZE, BUFFERS)` JSON artifacts, `pgbench` summaries, `pg_stat_statements` snapshots, Locust CSVs, and Gate 4 replication/HAProxy views). Uncollected metrics display **"Not yet collected (Gate X)"** instead of placeholders.
2. **Strict Baseline vs. Optimized Separation:** Every recorded run carries immutable metadata:
   - `run_id` (timestamp + label, e.g., `20261215_baseline_0001` vs. `20261215_indexed_0002`)
   - `schema_revision` (`alembic current`, e.g., `20261207_0001` vs. `0002_*`)
   - `dataset_seed`, fixed `as_of` timestamp, and verified row counts (`users`, `pickup_orders`, `order_items`)
   - `topology` (`single_primary` in Gate 3 vs. `primary_plus_2_replicas_haproxy` in Gate 4)
3. **Primary Node Prerequisites (Coordinated with Michell — Windows 3, Gate 3–4):**
   - **`pg_stat_statements`:** Must be added to `shared_preload_libraries = 'pg_stat_statements'` in `postgresql.conf`, followed by restarting the `postgresql-x64-18` service and running `CREATE EXTENSION IF NOT EXISTS pg_stat_statements;` inside `coffee_db`.
   - **Least-privilege monitoring role (`jc_monitor`):** Michell creates a dedicated read-only login role granted **`pg_monitor`** membership (plus `SELECT` on app tables as needed). Without `pg_monitor`, PostgreSQL hides other sessions' query text in `pg_stat_statements` and WAL positions in `pg_stat_replication`/`pg_replication_slots`. Never put passwords in Git or reuse the `postgres` superuser account.

---

## 2. Planned Metrics & Real Data Sources

| Category | Metric | Source | Gate |
| --- | --- | --- | --- |
| **SQL Plan & I/O** | Scan node (`Seq Scan` / `Parallel Seq Scan` vs. `Index Scan`), `Shared Hit/Read Blocks`, `Temp Blocks`, `Rows Removed by Filter` | `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` via [`../benchmarks/sql/workloads.sql`](../benchmarks/sql/workloads.sql) | **Gate 3** |
| **SQL Timing Distribution** | `median`, `mean`, `p95`, `p99`, TPS across 20–30+ runs / 60s window | `pgbench -n -f ... -T 60` or repeated `\timing` runs | **Gate 3** |
| **Workload SQL Stats** | `calls`, `total_exec_time`, `mean_exec_time`, `stddev_exec_time`, `rows`, `shared_blks_hit/read` | PostgreSQL `pg_stat_statements` (reset with `pg_stat_statements_reset()` before each run) | **Gate 3** |
| **HTTP Load & Errors** | Throughput (RPS), `p50`/`p95`/`p99` response time, failure rate (`409`/`422`/`500`/`503`) | Locust `--csv` output (`*_stats.csv`, `*_stats_history.csv`) coordinated with Ralph | **Gate 3–4** |
| **Host OS Telemetry** | CPU utilization %, available/used RAM, disk free space | Lightweight OS sampling on DB/API hosts during runs | **Gate 3–4** |
| **Node Health** | Up/down status, PostgreSQL version, active connections, `pg_is_in_recovery()` | Read-only checks via `jc_monitor` across Primary (Michell), Replica A (Diane), Replica B (Rei) | **Gate 4** |
| **Logical Replication Lag & Slot WAL** | `sent_lsn`, `replay_lsn`, `replay_lag_bytes`, `write_lag`/`flush_lag`/`replay_lag`, **retained WAL per slot** | Primary `pg_stat_replication` + **`pg_replication_slots`** + Subscribers `pg_stat_subscription` | **Gate 4** |
| **Read Distribution** | Connection counts & query activity split between Replica A vs. Replica B | HAProxy stats endpoint (Diane) + `pg_stat_activity` / `inet_server_addr()` on Replicas A & B | **Gate 4** |

---

## 3. Read-Only PostgreSQL Monitoring Queries (`jc_monitor` with `pg_monitor`)

### Gate 3: Top Slow / Most Expensive Queries (`pg_stat_statements`)
```sql
SELECT
    queryid,
    calls,
    ROUND(mean_exec_time::numeric, 3) AS mean_ms,
    ROUND(total_exec_time::numeric, 2) AS total_ms,
    rows,
    shared_blks_hit,
    shared_blks_read,
    LEFT(query, 120) AS query_snippet
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 15;
```

### Gate 4: Primary Replication Lag (`pg_stat_replication`)
```sql
SELECT
    application_name,
    client_addr,
    state,
    pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS replay_lag_bytes,
    write_lag,
    flush_lag,
    replay_lag
FROM pg_stat_replication;
```

### Gate 4: Primary Replication Slot WAL Retention (`pg_replication_slots`)
Watches for disconnected subscribers causing retained WAL to pile up on **Windows 3 (Michell)**:
```sql
SELECT
    slot_name,
    slot_type,
    active,
    confirmed_flush_lsn,
    pg_wal_lsn_diff(pg_current_wal_lsn(), confirmed_flush_lsn) AS retained_wal_bytes
FROM pg_replication_slots;
```

### Gate 4: Subscriber Apply Status (`pg_stat_subscription` on Replica A / Replica B)
```sql
SELECT
    subname,
    pid,
    received_lsn,
    latest_end_lsn,
    last_msg_send_time,
    last_msg_receipt_time,
    latest_end_time
FROM pg_stat_subscription;
```

---

## 4. Phased Implementation Plan

1. **Gate 1 (Done):** Approved Option B metrics, run-metadata format, `jc_monitor` (`pg_monitor`) role, and `pg_stat_statements` prerequisites with Michell (#3), Ralph (#6/#9), Menard (#2), Diane (#5/#13), and Rei (#4/#10).
2. **Stage 1 — Standalone Live Operations Dashboard (Implemented in `monitoring/`):**
   - `monitoring/app.py`: Zero-Node/zero-CDN standalone HTTP server serving the full-screen `kro.` dashboard (`/`), `/health`, `/api/monitor/snapshot`, and `/api/monitor/benchmarks`.
   - `monitoring/collector.py`: Read-only 2-second background collector enforcing `-c default_transaction_read_only=on`, polling Primary/Replicas (`pg_stat_replication`, `pg_replication_slots`, `pg_stat_subscription`, `pg_stat_statements`, `pg_stat_activity`, `pg_stat_user_tables`, `pg_stat_database`), HAProxy `;csv` stats, FastAPI `/api/v1/telemetry/recent`, and `psutil` node agents (plus local Windows 2 `psutil` host metrics). Zero fake pulses — wire animations trigger strictly from observed real deltas, and unconfigured Replicas/HAProxy cleanly display "Not connected".
   - `monitoring/node_agent.py`: Lightweight `psutil` host metrics exporter (CPU %, RAM %, Disk Read/Write MB/s, Network RX/TX KB/s) that can run on any participating laptop.
   - `monitoring/static/`: 100% offline light-mode `kro.`-themed UI (`index.html`, `styles.css`, `dashboard.js`) aligned with `site-docs/monitoring-blueprint.html` — featuring 6 top KPI cards, a live top-down 6-laptop SVG topology, HAProxy/Replication/Engine vitals, real SVG telemetry charts, and a `Gate 3 Benchmarks (run_sql_benchmarks.py)` tab with automatic Before vs. After comparison.
3. **Gate 3 & Gate 4 Wiring:**
   - Install `psycopg[binary]` (`pip install -r monitoring/requirements.txt`) when connecting to Michell's Primary PostgreSQL 18 (`jc_monitor`).
   - Run `benchmarks/run_sql_benchmarks.py` and save real `EXPLAIN (ANALYZE, BUFFERS)` JSON artifacts into `benchmarks/results/` (`baseline.json` and `indexed.json`) — `/api/monitor/benchmarks` loads them automatically and computes the Before vs. After speedup table.
   - Point `monitoring/.env` (or OS environment variables) at Gate 3/4 LAN endpoints (`PRIMARY_DSN`, `PGPASSWORD`, `REPLICA_A_DSN`, `REPLICA_B_DSN`, `HAPROXY_STATS_URL`, `FASTAPI_TELEMETRY_URL`, `NODE_AGENT_URLS`).

---

## 5. Quick Start (Windows 2 — JC)

### A. Configure local environment (never commit `monitoring/.env`!)
Copy `monitoring/.env.example` to `monitoring/.env` and edit only the endpoints that are currently online.

### B. Run in **Anaconda Prompt** (`(base)`)
Open **two** Anaconda Prompt windows in `C:\Users\Jazel\Desktop\dbms-project`:

**Terminal 1 — Local host hardware metrics exporter (`psutil`):**
```bat
cd C:\Users\Jazel\Desktop\dbms-project
python monitoring\node_agent.py --node-name primary --host 127.0.0.1 --port 9100
```

**Terminal 2 — Standalone `kro.` Live DBMS Operations Dashboard:**
```bat
cd C:\Users\Jazel\Desktop\dbms-project
python monitoring\app.py
```

Open **`http://127.0.0.1:8050/`** in your browser (press `F11` for full-screen defense mode).

### C. Run in **Windows PowerShell** (when Anaconda isn't on default `PATH`)
```powershell
cd C:\Users\Jazel\Desktop\dbms-project
& 'C:\Users\Jazel\anaconda3\python.exe' monitoring\node_agent.py --node-name primary --host 127.0.0.1 --port 9100
```
In a second PowerShell window:
```powershell
cd C:\Users\Jazel\Desktop\dbms-project
& 'C:\Users\Jazel\anaconda3\python.exe' monitoring\app.py
```

### D. Optional: Enable live PostgreSQL 18 polling (`psycopg`)
The dashboard UI and `node_agent.py` run with zero extra installs when `psutil` is already present. To poll live PostgreSQL 18 nodes via `jc_monitor`, install the driver inside an isolated virtual environment (or Anaconda env):
```bat
pip install -r monitoring\requirements.txt
```

### E. Run automated verification tests
**Anaconda Prompt:**
```bat
python -B -m unittest discover -s monitoring/tests -v
```
**PowerShell:**
```powershell
& 'C:\Users\Jazel\anaconda3\python.exe' -B -m unittest discover -s monitoring/tests -v
```

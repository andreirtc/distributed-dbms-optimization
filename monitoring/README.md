# DBMS Performance & Distributed Monitoring Plan (Windows 2 — JC)

> **Owner:** JC (`@jcfe13`) — **Windows 2 (JC)**  
> **Scope:** Gate 1 plan for Gate 3 SQL/API observability and Gate 4 distributed node/replication monitoring.  
> **Rule (`AGENTS.md` Rule 7 & 11):** Zero fake metrics, zero `sleep()` delays, and no full PostgreSQL database copy or bulk dataset stored on Windows 2.

---

## 1. Design Principles

1. **Evidence-only dashboard:** Every panel in the monitoring dashboard must read from saved real measurements (PostgreSQL stats views, `EXPLAIN (ANALYZE, BUFFERS)` JSON artifacts, Locust CSVs, and OS telemetry). Unimplemented metrics display **"Not yet collected (Gate X)"** rather than placeholder numbers.
2. **Strict Baseline vs. Optimized Separation:** Every recorded run carries immutable metadata:
   - `run_id` (timestamp + label, e.g., `20261215_baseline_0001` vs. `20261215_indexed_0003`)
   - `schema_revision` (`alembic current`, e.g., `20261207_0001` vs. `0003_*`)
   - `dataset_seed` and verified row counts (`pickup_orders`, `order_items`, `order_item_options`)
   - `topology` (`single_primary` in Gate 3 vs. `primary_plus_2_replicas_haproxy` in Gate 4)
3. **Least-privilege read-only access:** Connect to PostgreSQL nodes only with a dedicated read-only monitoring role (e.g., `jc_monitor` with `pg_monitor` membership and `SELECT` on app tables) configured via `.env` / environment variables—never store passwords in Git or reuse the `postgres` superuser password.

---

## 2. Planned Metrics & Real Data Sources

| Category | Metric | Source | Gate |
| --- | --- | --- | --- |
| **SQL Plan & I/O** | Scan node (`Seq Scan` vs `Index Scan`), `Execution Time`, `Planning Time`, `Shared Hit/Read Blocks`, `Temp Blocks` | `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` via [`../benchmarks/sql/workloads.sql`](../benchmarks/sql/workloads.sql) | **Gate 3** |
| **Workload SQL Stats** | `calls`, `total_exec_time`, `mean_exec_time`, `stddev_exec_time`, `rows`, `shared_blks_hit/read` | PostgreSQL `pg_stat_statements` extension | **Gate 3** |
| **HTTP Load & Errors** | Throughput (RPS), `p50`/`p95`/`p99` response time, failure rate (`409`/`422`/`500`/`503`) | Locust `--csv` output (`*_stats.csv`, `*_stats_history.csv`) coordinated with Ralph | **Gate 3–4** |
| **Host OS Telemetry** | CPU utilization %, available/used RAM, disk free space | Lightweight OS sampling on DB/API hosts (PowerShell `Get-Counter` / `psutil` / macOS `vm_stat`) during runs | **Gate 3–4** |
| **Node Health** | Up/down status, PostgreSQL version, active connections, `pg_is_in_recovery()` | Read-only `SELECT` checks across Primary (Michell), Replica A (Diane), Replica B (Rei) | **Gate 4** |
| **Logical Replication Lag** | `sent_lsn`, `write_lsn`, `flush_lsn`, `replay_lsn`, `write_lag`, `flush_lag`, `replay_lag` | Primary `pg_stat_replication` + Subscribers `pg_stat_subscription` | **Gate 4** |
| **Read Distribution** | Connection counts & query activity split between Replica A vs. Replica B | HAProxy stats endpoint (Diane) + `pg_stat_activity` on Replica A & Replica B | **Gate 4** |

---

## 3. Useful PostgreSQL Monitoring Queries (Read-Only)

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
    pg_wal_lsn_diff(sent_lsn, replay_lsn) AS replay_lag_bytes,
    write_lag,
    flush_lag,
    replay_lag
FROM pg_stat_replication;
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

1. **Gate 1 (Current):** Approve metrics, run-metadata format, and read-only role requirements with Michell (#3), Ralph (#6/#9), Menard (#2), Diane (#5), and Rei (#4).
2. **Gate 3:** Add lightweight Python metric-collection & export scripts under `monitoring/` (storing small summary JSONs locally, never bulk data in Git) and build a clean dashboard rendering **Baseline vs. Optimized** comparisons from actual exported files.
3. **Gate 4:** Extend the collector with per-node health polling, replication lag (`pg_stat_replication` / `pg_stat_subscription`), and HAProxy read-replica connection distribution.

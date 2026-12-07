# Replica A (macOS) & Local Network Preparation Plan

> **Status:** Gate 0–1 checklist and preparation plan only. **No LAN firewall changes, remote `listen_addresses` exposure, or live replication subscriptions are configured yet.** Live Replica A setup waits for **Gate 1** (approved schema/ERD) and **Gate 4** (Primary ready + LAN validated).
>
> **Owner:** Diane (`MacBook M2 (Diane)`) — Replica A, Local Networking & HAProxy  
> **Coordinated with:** `Windows 3 (Michell)` (Primary DB) and `Windows 4 (Rei)` (Replica B & Backup/Recovery)  
> **Related Issue:** `#5` — MacOS PostgreSQL, Local Networking and HAProxy Preparation

---

## 1. Verified Gate 0 macOS Tool Environment

Recorded on `MacBook M2 (Diane)` during Gate 0 inspection:

| Tool / Item | Observed Value / Status | Verification Command | Notes |
| :--- | :--- | :--- | :--- |
| **Hardware Arch** | `arm64` (Apple Silicon) | `uname -m` | Native Homebrew prefix `/opt/homebrew` |
| **macOS Version** | `macOS 15.3` (`24D60`) | `sw_vers` | Verified |
| **Git** | `git version 2.39.5 (Apple Git-154)` | `git --version` | Verified |
| **Homebrew** | `Homebrew 7.0.19` | `brew --version` | Verified |
| **PostgreSQL 18 Client** | `psql (PostgreSQL) 18.7 (Homebrew)` | `/opt/homebrew/opt/postgresql@18/bin/psql --version` | Data dir `/opt/homebrew/var/postgresql@18` (`PG_VERSION` = `18`) |
| **PostgreSQL 18 Service** | `postgresql@18` `started` (`LaunchAgents`) | `brew services list` | Running locally; default `listen_addresses` (`localhost`) unchanged |
| **PostgreSQL Readiness** | `localhost:5432 - accepting connections` | `/opt/homebrew/opt/postgresql@18/bin/pg_isready -h localhost -p 5432` | Verified locally |
| **PostgreSQL Server Build** | `PostgreSQL 18.7 (Homebrew) on aarch64-apple-darwin24.6.0, compiled by Apple clang version 17.0.0 (clang-1700.6.4.2), 64-bit` | `/opt/homebrew/opt/postgresql@18/bin/psql -d postgres -c "SELECT version();"` | Verified live local server |
| **Local-Only Exposure Check** | No overrides in `postgresql.conf` / `postgresql.auto.conf` | `grep -E "^(listen_addresses\|port\|wal_level)" /opt/homebrew/var/postgresql@18/postgresql*.conf` | Confirms `localhost:5432` only; no premature LAN exposure or replication |
| **HAProxy** | Not installed yet | `brew list --versions haproxy` | Intentionally deferred to **Gate 4** |

### Reproducible macOS Gate 0 Verification Commands
Run these anytime on `MacBook M2 (Diane)` to re-verify the local PostgreSQL 18.7 installation without exposing it on the LAN:

```bash
uname -m
sw_vers
git --version
brew --version
brew services list
"$(brew --prefix postgresql@18)/bin/pg_isready" -h localhost -p 5432
"$(brew --prefix postgresql@18)/bin/psql" -d postgres -c "SELECT version();"
```

---

## 2. Offline LAN & Router Checklist (Unverified Until Gate 4 Testing)

Target network hardware documented in `AGENTS.md` and `DBMS_PROJECT_SETUP_AND_ASSIGNMENTS.md`:
* **Primary Router:** PLDT FiberHome HG6245D (5 GHz band preferred; offline standalone LAN without WAN/fiber required for demo).
* **Fallback Router:** Tenda F6.
* **Fallback Trigger:** Because the PLDT FiberHome HG6245D was previously used as a Wi-Fi extender and standalone offline DHCP/client-to-client LAN has **not** been tested yet, switch all six laptops to the **Tenda F6** if the PLDT router fails to hand out offline DHCP leases, drops 5 GHz clients without WAN, or enforces AP/client isolation that cannot be disabled. Re-run the full checklist below on whichever router is chosen.

### Planned Database & Proxy Port Checklist (Gate 4 — Not Active Yet)

| Node | Service | Proposed Port (Configurable) | Allowed Clients (Gate 4 Only) | Current Status |
| :--- | :--- | :--- | :--- | :--- |
| `Windows 3 (Michell)` | Primary PostgreSQL 18 | `5432` | Diane (HAProxy + Replica A), Rei (Replica B), JC (read-only metrics) | `[ ] Unverified / Gate 4` |
| `MacBook M2 (Diane)` | Replica A PostgreSQL 18 | `5432` | Diane (local HAProxy), JC (read-only metrics) | `[x] Localhost only (Gate 0)` |
| `Windows 4 (Rei)` | Replica B PostgreSQL 18 | `5432` | Diane (HAProxy), JC (read-only metrics) | `[ ] Unverified / Gate 4` |
| `MacBook M2 (Diane)` | HAProxy Write TCP Endpoint | `<WRITE_PORT>` (e.g., proposed `5433`) | `Windows 1 (Menard)` FastAPI | `[ ] Deferred to Gate 4` |
| `MacBook M2 (Diane)` | HAProxy Read TCP Endpoint | `<READ_PORT>` (e.g., proposed `5434`) | `Windows 1 (Menard)` FastAPI | `[ ] Deferred to Gate 4` |

*(Exact HAProxy ports and LAN IPs will be locked only after DHCP/router testing and team coordination in Gate 4.)*

### Explicit Assumption & Verification Tracker
All items below are **UNVERIFIED** today—do not assume subnet addresses or firewall behavior before running tests together on site:

| Check | Status | How to Verify (On-Site LAN / Gate 4) |
| :--- | :--- | :--- |
| Router DHCP works standalone without internet/WAN | `[ ] Unverified` | Connect 2+ laptops to router Wi-Fi with WAN disconnected; verify valid private IPv4 leases (`ipconfig getifaddr en0` on macOS). |
| Wi-Fi Client / AP Isolation is disabled | `[ ] Unverified` | Confirm laptops can reach each other by LAN IP (`ping -c 5 <PEER_IP>`). If pings fail despite valid DHCP leases, check router AP/client isolation settings. |
| Consistent / reserved LAN IPs for DB & API nodes | `[ ] Unverified` | Record DHCP reservations (or static DHCP leases) for Michell, Diane, Rei, Menard, JC, Ralph before locking configs. Never hardcode guessed `192.168.1.x` IPs. |
| Port `5432` TCP reachability (Primary & Replicas) | `[ ] Unverified` | From Menard/Diane, test `nc -zv <PRIMARY_IP> 5432` and `nc -zv <REPLICA_B_IP> 5432` once Gate 4 services bind to LAN. |
| HAProxy Write/Read TCP ports reachable by Menard | `[ ] Unverified` | From `Windows 1 (Menard)`, test TCP connectivity (`Test-NetConnection <HAPROXY_IP> -Port <PORT>`) to Diane's HAProxy listeners. |
| Wi-Fi bandwidth/latency baseline (`ping` & `iperf3`) | `[ ] Unverified` | Measure baseline RTT and throughput (`iperf3 -s` / `iperf3 -c <HOST_IP>`) separately from PostgreSQL query timings so Wi-Fi bottlenecks are not confused with SQL bottlenecks. |

---

## 3. macOS Firewall & PostgreSQL Port Security Checklist

* **Today (Gate 0–3):** Keep PostgreSQL bound to `localhost` only (`listen_addresses = 'localhost'`). Do **not** open `5432` to Wi-Fi or modify firewall rules yet.
* **At Gate 4 (after approval):**
  1. **macOS Firewall:** Verify `System Settings -> Network -> Firewall` allows incoming connections for `postgres` (Homebrew `postgresql@18`) and `haproxy` only while on the trusted project LAN.
  2. **`postgresql.conf` (Replica A):** Update `listen_addresses` only to `'localhost,<REPLICA_A_LAN_IP>'` (avoid leaving it wide open on public networks).
  3. **`pg_hba.conf` (Replica A):** Allow `scram-sha-256` authentication strictly for:
     * `<HAPROXY_LAN_IP>/32` (or local `127.0.0.1/32` if HAProxy runs on the same MacBook M2)
     * `Windows 1 (Menard)` / `Windows 2 (JC)` read-only monitoring if approved
     * Never use `trust` auth over LAN and never commit `pg_hba.conf` credentials or `.env` files to Git.

---

## 4. Replica A Logical Subscriber Plan (Coordinated with Michell & Rei)

### A. Primary Prerequisites (`Windows 3 (Michell)`)
Before Replica A can subscribe in Gate 4:
1. Primary `postgresql.conf` sets `wal_level = logical` (requires primary PostgreSQL restart) and sufficient `max_replication_slots` / `max_wal_senders` (at least 1 slot/sender per replica + headroom).
2. Primary creates a least-privilege replication role (e.g., `replicator` with `REPLICATION` and `SELECT` on published tables—no `SUPERUSER` needed for standard logical replication if table ownership/permissions are granted cleanly).
3. Primary `pg_hba.conf` allows `host` connections with `scram-sha-256` from `<REPLICA_A_IP>/32` and `<REPLICA_B_IP>/32`.
4. Primary creates a `PUBLICATION` covering the approved Gate 1 coffee-shop tables.

### B. Subscriber Setup (`MacBook M2 (Diane)` — Gate 4 Only)
1. Create the target database matching the approved Gate 1 database name.
2. **Apply the exact approved Gate 1 schema DDL / Alembic migrations first** (tables, data types, PKs, constraints—without subscribing yet).
3. Create a **read-only application role** (`SELECT` only on replicated tables) used by Menard’s FastAPI `READ_DB_URL` so application queries cannot mutate subscriber data.
4. Create the subscription pointing to Michell's verified LAN IP (command template for Gate 4):
   ```sql
   CREATE SUBSCRIPTION sub_replica_a
   CONNECTION 'host=<PRIMARY_IP> port=5432 dbname=<APPROVED_DB> user=<REPL_USER> password=<REPL_PASS>'
   PUBLICATION <APPROVED_PUBLICATION>;
   ```
   *(Do not store real passwords in repository files; run interactively or via secure local env setup.)*

### C. Schema Changes, Sequence State & Operational Rules
1. **DDL (`CREATE TABLE`, `ALTER TABLE`, `CREATE INDEX`) is NOT replicated:**
   * Logical replication streams row data changes (`INSERT`, `UPDATE`, `DELETE`), **not** schema DDL.
   * Whenever Michell applies a reviewed Alembic migration on Primary, Diane (Replica A) and Rei (Replica B) must apply the matching DDL **in coordination** (apply schema changes on subscribers before/as new columns receive replicated writes, or replication workers will error and stall).
2. **Sequence State (`SERIAL` / `IDENTITY`) is NOT replicated:**
   * Sequence counters (`nextval`/`currval`) do not advance automatically on logical subscribers.
   * Keep Replica A **strictly read-only** for application traffic. If a subscriber were ever promoted to Primary during disaster recovery, sequences would need explicit `setval()` synchronization against `MAX(id)`.
3. **Replication Slot WAL Retention Hazard:**
   * Every active subscription maintains a replication slot on `Windows 3 (Michell)`. If `MacBook M2 (Diane)` stays disconnected for days while Michell runs bulk data loads, retained WAL files can fill Michell’s disk.
   * Between integration sessions, coordinate with Michell before heavy bulk loads or drop/recreate temporary test slots cleanly if nodes will be offline long-term.

---

## 5. Gate 4 Verification Steps for Replica A

Once connected in Gate 4, verify and record real observed results (never fabricate counts):

1. **On Replica A (`MacBook M2`):**
   ```sql
   SELECT subname, pid, received_lsn, latest_end_lsn, last_msg_receipt_time
   FROM pg_stat_subscription;
   ```
   Confirm an active `apply` worker (`pid IS NOT NULL`) and advancing LSN timestamps.
2. **On Primary (`Windows 3 (Michell)`):**
   ```sql
   SELECT application_name, client_addr, state, sent_lsn, write_lsn, flush_lsn, replay_lsn
   FROM pg_stat_replication;
   ```
   Confirm both `sub_replica_a` (`MacBook M2`) and `sub_replica_b` (`Windows 4`) appear as `streaming`.
3. **End-to-End Replication & Read-Only Check:**
   * Compare initial row counts on key tables between Primary and Replica A.
   * Insert a test row on Primary -> verify it appears on Replica A within expected LAN lag.
   * Attempt an `INSERT`/`UPDATE` on Replica A using the FastAPI read-only user -> verify PostgreSQL denies permission (`permission denied`).

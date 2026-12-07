# Replica B Preparation & Logical Replication Plan — Windows 4 (Rei)

**Owner / Laptop:** Rei — **Windows 4 (Rei)**  
**Role:** Replica B and Backup/Recovery Engineer  
**Document Stage:** **Gate 0–1 Preparation Plan** (*Not yet configured; live replication belongs to Gate 4, recovery rehearsal to Gate 5.*)  
**Related Issue:** GitHub Issue #4 (`PostgreSQL Backup, Restore and Replica B Preparation — Rei`)

> **Important boundary (`AGENTS.md`):**
> - Do **not** alter Windows 3 (Michell)'s primary database, open LAN firewalls, or create live subscriptions before Gate 1 schema approval and Gate 4 LAN readiness.
> - This planning document lives in `infra/backup/` (Rei's owned directory) during Gate 0–1; shared subscriber configurations will be coordinated with MacBook M2 (Diane) and Windows 3 (Michell) under `infra/replication/` in Gate 4.

---

## 1. Target Role of Replica B (Windows 4)

In the target 6-laptop architecture ([`AGENTS.md`](../../AGENTS.md)):
- **Windows 3 (Michell)** runs the authoritative **Primary PostgreSQL 18** server (all writes and critical reads).
- **MacBook M2 (Diane)** runs **Replica A** and **HAProxy** (exposing separate TCP write and read endpoints).
- **Windows 4 (Rei)** runs **Replica B** (logical subscription **`sub_replica_b`**), receiving replicated table data from Windows 3 (Michell) via **PostgreSQL 18 logical replication**, serving **read-only** traffic balanced by HAProxy alongside Replica A, and demonstrating controlled local **backup and recovery** verification. **Authoritative recovery backups come from the Primary (Windows 3 — Michell)**—not Replica B—because a logical replica can lag behind Primary and does not hold non-replicated cluster/sequence state.

---

## 2. Core PostgreSQL 18 Logical Replication Concepts & Limitations

| Concept | What It Means for Our Project |
| --- | --- |
| **Logical Publication** *(Primary — Michell)* | A named set of tables on Windows 3 (Michell) whose row-level `INSERT`, `UPDATE`, and `DELETE` changes are decoded from WAL (`wal_level = logical`) and streamed to subscribers. |
| **Logical Subscription** *(Replica B — Rei)* | A named subscriber object on Windows 4 (Rei) that connects to Michell's publication, performs an initial table snapshot copy, and continuously replays incoming DML changes using a replication slot on the primary. |
| **Replication Lag** | The delay between a commit on Windows 3 (Michell) and replay on Windows 4 (Rei). Monitored on the primary with `pg_stat_replication` (`sent_lsn`, `write_lsn`, `flush_lsn`, `replay_lsn`, `replay_lag`) and on Replica B with `pg_stat_subscription` / `pg_stat_subscription_stats`. |
| **Eventual Consistency** | Because logical replication is asynchronous by default, Replica B can briefly lag behind the primary. Therefore, **critical reads** (e.g., checkout stock validation, post-checkout verification, auth/writes) **must** go to the **Primary (Michell)**; only read-safe browsing/search/reporting queries go through HAProxy's read endpoint to Replicas A and B. |
| **DDL Limitations** | PostgreSQL logical replication does **not** automatically replicate DDL (`CREATE TABLE`, `ALTER TABLE`, `DROP TABLE`, index changes). Any approved Alembic migration must be applied to **both** primary and subscribers in coordinated order before/during replication. |
| **Sequence Behavior** | Sequence values (`IDENTITY` / `SERIAL` counters) are **not** automatically kept in sync with replicated row changes. Replica B cannot blindly accept writes without resynchronizing sequences first. |
| **WAL Retention Risk** | While a logical replication slot exists on Windows 3 (Michell), disconnecting Replica B for days forces the primary to retain unconsumed WAL files and can fill primary disk space. Michell should configure **`max_slot_wal_keep_size`** in `postgresql.conf` as a disk-protection cap, and the team should drop/pause test slots cleanly when laptops are apart. |
| **Replica ≠ Backup** | Logical replication copies human mistakes (`DELETE`, `TRUNCATE`, bad `UPDATE`) within seconds. Replicas provide read scale/availability; **authoritative recovery backups (`pg_dump -Fc`) must be taken from the Primary (Windows 3 — Michell)** and stored outside Git to recover from accidental data loss. |

---

## 3. Read-Only Application Expectations on Replica B

When Gate 4 integration starts:
1. **Dedicated least-privilege app role:** Create a read-only PostgreSQL role on Replica B with `CONNECT`, `USAGE` on schema, and `SELECT` on replicated tables—**never** `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, or superuser privileges.
2. **Enforce read-only transactions:** Configure the read-only role with `ALTER ROLE <app_ro_role> SET default_transaction_read_only = on;` (and/or `default_transaction_read_only` on the subscriber session) so accidental writes from the API fail immediately rather than causing primary/subscriber key conflicts.
3. **Separate roles by responsibility:**
   - **Replication apply:** uses the subscription's dedicated replication credentials on the primary (`REPLICATION` + `SELECT` on published tables).
   - **Application read queries (via HAProxy):** uses the read-only role only.
   - **Local backups (`pg_dump`):** uses local backup/admin credentials stored outside Git (never committed in `.env` or scripts).

---

## 4. Gate 4 Prerequisites & Coordination Checklist

### With Michell — Windows 3 (Primary PostgreSQL Administrator)
- [ ] **PostgreSQL 18.x major-version parity** verified across Windows 3 (Michell), MacBook M2 (Diane), and Windows 4 (Rei).
- [ ] **Approved Gate 1 schema & Alembic migrations** locked and applied identically on Windows 3 and Windows 4 *before* creating the subscription.
- [ ] **Primary `postgresql.conf` settings (Gate 4 only):** `wal_level = logical`, sufficient `max_wal_senders` and `max_replication_slots`, **`max_slot_wal_keep_size`** configured to cap WAL retention if a replica disconnects, and `listen_addresses` scoped to the offline LAN interface (not public WAN).
- [ ] **Primary `pg_hba.conf` (Gate 4 only):** `host` entry restricted to the offline LAN subnet using `scram-sha-256` for the dedicated replication role (never `trust`).
- [ ] **Primary publication created** covering the approved tables (tables must have primary keys or explicit `REPLICA IDENTITY` for `UPDATE`/`DELETE` replication).
- [ ] **Migration & slot discipline agreed:** coordinate schema changes so subscribers apply matching DDL before conflicting DML arrives, and drop unused test slots after integration sessions.

### With Diane — MacBook M2 (Replica A, Networking & HAProxy)
- [ ] **Offline LAN verified:** PLDT FiberHome HG6245D (5 GHz preferred; Tenda F6 fallback) confirmed working without WAN, with client-to-client connectivity enabled (no AP/client isolation).
- [ ] **Stable LAN addressing:** DHCP reservations or verified LAN IPs documented at integration time (never hardcoded as `192.168.1.x` in advance).
- [ ] **Connectivity verified:** `ping` and TCP port `5432` reachability confirmed between Windows 4 (Rei), Windows 3 (Michell), and MacBook M2 (Diane).
- [ ] **Windows Firewall (Gate 4 only):** inbound port `5432` rule on Windows 4 scoped strictly to the private LAN subnet (or Diane's HAProxy/monitoring IPs), not public networks.
- [ ] **HAProxy read-endpoint & lag-based health check coordination:** Diane configures HAProxy's TCP read endpoint to balance **new TCP connections** across Replica A (Diane) and Replica B (Rei); Menard's FastAPI chooses read vs. write endpoints (HAProxy does not parse SQL). Note that HAProxy's basic `pgsql-check` only confirms PostgreSQL accepts connections—it does **not** detect a stalled or heavily lagged replica on its own, so plan a **lag-based health check** (or monitoring threshold on `pg_stat_subscription` / `pg_stat_replication` replay lag) to mark or remove a stale replica before serving outdated reads.
- [ ] **Shared `infra/replication/` config:** finalize matching subscriber setup/verification scripts jointly with Diane in Gate 4.

### With JC (Windows 2 — Monitoring) & Menard (Windows 1 — FastAPI)
- [ ] **JC:** Provide read-only monitoring credentials in Gate 4 so the monitoring dashboard can query real replication status/lag (never share the `postgres` superuser password).
- [ ] **Menard:** Confirm FastAPI routes read-safe queries to HAProxy's read endpoint and all writes/critical reads to HAProxy's write endpoint (Primary).

---

## 5. Gate 4 Validation & Gate 5 Recovery Rehearsal Plan (Later Phases)

### Gate 4 Validation Steps (Planned — Not Run Yet)
1. Apply approved Gate 1 schema migrations on Windows 4 (Rei).
2. Create logical subscription **`sub_replica_b`** (matching Diane's `sub_replica_a` naming in `pg_stat_replication`) pointing to Windows 3 (Michell)'s publication and verify initial snapshot sync (`srsubstate = 'r'` in `pg_subscription_rel`).
3. Insert/update a small test record on Primary and verify it replicates to Replica B with matching row counts and values.
4. Confirm the read-only application role can `SELECT` from Replica B and is rejected on `INSERT`/`UPDATE`/`DELETE`.
5. Record actual replication lag (`pg_stat_subscription` / `pg_stat_replication`) and verify live read connections arriving on **both** Replica A and Replica B during HAProxy tests.

### Gate 5 Backup/Recovery & Manual Failover Rehearsal (Planned — Not Run Yet)
1. Rehearse a controlled **small-database backup and restore** (`pg_dump -Fc` → `pg_restore --single-transaction --exit-on-error`) and verify row counts + representative records locally.
2. Document and rehearse any team-agreed **manual recovery/promotion procedure** (including dropping/disabling stale subscriptions and resynchronizing sequences if a replica were ever manually promoted in an emergency) and record **observed test results** before making any failover claims during defense.

---

## 6. Authoritative References (PostgreSQL 18)

- PostgreSQL 18 Backup and Restore: https://www.postgresql.org/docs/18/backup.html
- PostgreSQL 18 Logical Replication: https://www.postgresql.org/docs/18/logical-replication.html
- PostgreSQL 18 Logical Replication Restrictions: https://www.postgresql.org/docs/18/logical-replication-restrictions.html

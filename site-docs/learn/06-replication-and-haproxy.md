# Module 06 — Offline LAN, Logical Replication & HAProxy

**Lead Owners:** Diane (Replica A, LAN & HAProxy — MacBook M2), Rei (Replica B — Win 4), Michell (Primary — Win 3)
**Why it matters:** This is Gate 4–5 of our project and one of the most impressive topics you can explain clearly in a defense or systems interview—*especially* knowing the real limitations instead of pretending magic happens.

---

## 1. Target Topology (Remember: 3 DB Nodes, 6 Team Laptops)

```text
Browser / Ralph (Locust)
        │  local 5 GHz Wi-Fi (PLDT HG6245D / Tenda F6 fallback — NO internet needed)
        ▼
Menard (Win 1): Storefront + FastAPI
        │
        ├── WRITE & critical reads ───────────────► Diane (Mac M2): HAProxy Write Port
        │   (checkout, stock check, login)                   │
        │                                                    ▼
        │                                           Michell (Win 3): PRIMARY PostgreSQL 18
        │                                                    │
        │                                       logical replication (WAL stream)
        │                                           ┌────────┴────────┐
        │                                           ▼                 ▼
        └── SAFE READS ──► Diane (Mac M2): HAProxy Read Port   Rei (Win 4): Replica B
            (catalog, analytics,     ├──► Diane: Replica A
             non-critical reports)   └──► Rei:   Replica B

JC (Win 2): Monitoring Dashboard (read-only role querying metrics/lag)
```

---

## 2. The Small Details That Trip Everyone Up (Memorize These!)

### Detail 1 — How Logical Replication Works (`wal_level = logical`)
- Every committed change on Michell's **Primary** is written to the **WAL (Write-Ahead Log)**.
- Setting `wal_level = logical` in `postgresql.conf` (requires a PostgreSQL restart) lets PostgreSQL decode row-level `INSERT`/`UPDATE`/`DELETE` events and stream them over TCP to subscribers.
- Michell creates a **Publication** (`CREATE PUBLICATION ... FOR TABLE ...`).
- Diane (Replica A) and Rei (Replica B) each create a **Subscription** (`CREATE SUBSCRIPTION ... CONNECTION '...' PUBLICATION ...`) that copies existing rows first and then streams live changes.

### Detail 2 — ALWAYS Use an Explicit Table List (Exclude `alembic_version`!)
- **DANGEROUS:** `CREATE PUBLICATION coffee_pub FOR ALL TABLES;`
  - That also replicates Alembic's internal `alembic_version` table! When you run `alembic upgrade head` on Replicas before Primary, the Primary's later update to `alembic_version` collides and breaks replication.
- **SAFE:** List only our approved Option B tables explicitly:
  ```sql
  CREATE PUBLICATION coffee_pub FOR TABLE
      users, branches, products, branch_stock, pickup_orders, order_items;
  ```

### Detail 3 — What Logical Replication Does NOT Copy Automatically
1. **DDL (Schema changes like `CREATE TABLE` or `ALTER TABLE`):** You must apply matching Alembic migrations on **Replicas A & B FIRST**, and then on **Primary** (for additive changes), so subscribers always understand incoming columns.
2. **Sequence state (`SERIAL` / `IDENTITY`):** Sequence counters do not auto-sync. Using **`UUID`** primary keys on `users` and `pickup_orders` avoids sequence drift completely!
3. **Truncate/role permissions:** Keep subscribers **read-only** for the application (`coffee_readonly` role) so nobody accidentally writes directly to a replica and causes primary-key conflicts when Primary replicates the same row.

### Detail 4 — Replication Slots & Disk Space Warning!
- Each subscription creates a **replication slot** on Michell's Primary.
- If Rei or Diane shuts down their laptop for 3 days while Michell keeps loading millions of synthetic rows, the Primary **holds onto WAL files on disk** waiting for the offline replica—and can fill Michell's SSD!
- **Rule:** Only create live subscriptions during active Gate 4–5 integration sessions, or drop/disable unused slots cleanly when done.

### Detail 5 — Replication Lag & Eventual Consistency
- Changes arrive on Replica A and Replica B a few milliseconds (or seconds under heavy load) *after* Primary commits. That delay is **replication lag**.
- Because of lag, **checkout, stock checks (`FOR UPDATE`), and login/session writes MUST go to the Primary**. If checkout checked stock on a lagging replica, two people could buy the last croissant!
- Safe reads (catalog browsing, branch sales reports, monitoring queries) can safely go to replicas.

### Detail 6 — HAProxy Balances TCP *Connections*, NOT Individual SQL Queries!
- **Common myth:** "HAProxy inspects SQL and sends `SELECT` to replicas and `INSERT` to primary." **FALSE!**
- HAProxy runs in **`mode tcp`**. It does not parse PostgreSQL SQL.
- Instead, Diane configures **two separate ports** on HAProxy:
  - **Write port** (e.g., `:5433`) → forwards **only** to Michell's Primary.
  - **Read port** (e.g., `:5434`) → round-robins **new TCP connections** across Diane (Replica A) and Rei (Replica B) with health checks (`pgsql-check` or TCP check).
- **FastAPI** decides whether each route uses the Write DB engine or the Read DB engine.
- **Connection pooling caveat:** If FastAPI opens just 1 long-lived persistent read connection, HAProxy pins that 1 connection to a single replica forever! To demonstrate load spread across **both** Replica A and Replica B, use multiple concurrent connections/users (e.g., Locust) or short-lived test connections, and verify hits on *both* replicas.

### Detail 7 — Offline Local LAN Checklist (Zero Internet Required)
Before Gate 4 integration on the **PLDT FiberHome HG6245D** (or **Tenda F6** fallback):
1. Unplug WAN/fiber to prove **zero internet** is required.
2. Verify **AP / Client Isolation is OFF** (if on, laptops can't talk to each other!).
3. Check each laptop's LAN IP (`ipconfig` on Windows, `ipconfig getifaddr en0` on macOS, `ip a` on Linux) — never hardcode `192.168.1.x` before checking the router's actual subnet.
4. Test basic connectivity (`ping <primary-ip>`) and PostgreSQL TCP port (`pg_isready -h <primary-ip> -p 5432`) after opening Windows Firewall / macOS Firewall **only for the private LAN subnet**.
5. Measure baseline Wi-Fi speed (`ping` / `iperf3`) separately so you know whether a slowdown is Wi-Fi or PostgreSQL.

---

## 3. Verification Commands You Will Run in Gate 4 (Not Today!)

*(Keep PostgreSQL on `localhost` during Gates 1–3. Run these only during Gate 4 integration.)*

```sql
-- On Primary (Michell — Win 3): check active replicas and replication lag in bytes
SELECT client_addr, application_name, state,
       pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS lag_bytes
FROM pg_stat_replication;

-- On Replica A (Diane) or Replica B (Rei): check subscription sync state
SELECT subname, pid, received_lsn, latest_end_lsn, latest_end_time
FROM pg_stat_subscription;

-- Prove which replica answered a read connection through HAProxy Read Port:
SELECT inet_server_addr(), current_database(), count(*) FROM pickup_orders;
```

---

## 4. Professor Defense Q&A

1. **Q: Does HAProxy automatically send `SELECT` queries to replicas and `INSERT` queries to the primary?**
   **A:** No. HAProxy operates at the TCP layer and only balances *new connections* across backends. Our FastAPI backend explicitly chooses the Write endpoint (Primary) for mutations and critical reads, and the Read endpoint (Replicas A & B) for safe reads.
2. **Q: Why must checkout read `branch_stock` from the Primary instead of a Replica?**
   **A:** Replicas are eventually consistent and can lag behind the Primary by milliseconds or seconds. Reading stale stock from a replica during checkout could allow overselling; also replicas are read-only and cannot hold checkout `FOR UPDATE` write locks.
3. **Q: What happens if Michell runs `ALTER TABLE` on the Primary during Gate 4?**
   **A:** PostgreSQL logical replication does not replicate DDL automatically. If a new column is added on Primary before Replicas, replication pauses with an error until matching migrations are applied on Replica A and Replica B.
4. **Q: Why did you exclude `alembic_version` from `CREATE PUBLICATION`?**
   **A:** Because each replica runs Alembic locally for DDL updates. Replicating `alembic_version` from Primary would cause primary-key conflicts on the replicas.
5. **Q: Why might one replica look busier than the other even with HAProxy round-robin enabled?**
   **A:** Because HAProxy balances *new TCP connections*, not individual queries. If the app reuses one pooled connection, all queries on that connection go to whichever replica it first connected to.

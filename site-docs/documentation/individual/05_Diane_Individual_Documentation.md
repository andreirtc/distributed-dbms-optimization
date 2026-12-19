# Individual Technical Documentation — Diane

## PostgreSQL 18 Replica A, Offline Static PLDT LAN Networking & HAProxy Layer-4 Routing

| Field | Specification |
| --- | --- |
| **Team Member** | Diane |
| **Assigned Hardware Node** | MacBook M2 (`192.168.1.105`, Subnet `192.168.1.0/24`, Gateway `192.168.1.1`) |
| **Bound Network Services** | PostgreSQL 18.7 Replica A (`:5432`, `sub_replica_a`); HAProxy `:5433` (Write), `:5434` (Read), `:8404` (`/stats;csv`) |
| **Primary Responsibilities** | Offline Static PLDT LAN Architecture, macOS PostgreSQL 18 Replica A Provisioning, HAProxy Layer-4 Read/Write TCP Proxy Configuration & Read-Split Verification |
| **Merged Pull Requests** | PR #13, PR #46 |
| **Project Title** | Distributed Coffee Shop & Bakehouse DBMS (`kro.`) |
| **Date** | December 19, 2026 |

---

## Part A — Whole-System Distributed DBMS Mastery

### A.1 Six-Laptop Offline Distributed Architecture

The `kro.` distributed coffee shop and bakehouse database application executes entirely offline across six laptops connected via a dedicated PLDT FiberHome HG6245D wireless LAN (`192.168.1.0/24`, mask `255.255.255.0`, gateway `192.168.1.1`) with zero cloud databases or internet dependencies. Ralph's Chromebook (`192.168.1.106`) drives browser and Locust HTTP requests to Menard's Windows 1 HTTPS application tier (`https://192.168.1.36:8443`). Menard connects through my HAProxy instance on MacBook M2 (`192.168.1.105`), which cleanly splits write connections (`:5433` -> Michell's Primary PostgreSQL 18.7 on Windows 3 at `192.168.1.38:5432`) from read-only catalog connections (`:5434` -> round-robin balanced across my local Replica A at `192.168.1.105:5432` and Rei's Replica B on Windows 4 at `192.168.1.104:5432`). JC (`192.168.1.102`, Windows 2) runs SQL benchmarks and hosts the standalone live operations dashboard (`http://192.168.1.102:8050`), polling all three PostgreSQL nodes and my HAProxy `:8404/stats;csv` endpoint every 2 seconds.

### A.2 Option B Seven-Table Relational Schema & Controlled Denormalization

To follow faculty guidance against unnecessary 2NF–5NF over-normalization, the team adopted **Option B: seven relational tables** (`users`, `user_sessions`, `branches`, `products`, `branch_stock`, `pickup_orders`, and `order_items`), retiring five extra category and option-lookup tables. Six domain tables replicate from Primary through `coffee_pub`, whereas `user_sessions` stays strictly **Primary-only** so ephemeral session cookies never replicate across the LAN. Three fixed pickup branches (`'sta-mesa'`, `'valenzuela'`, `'quezon-city'`) and 120 menu items produce 360 lockable `branch_stock` rows. `products.options_json` (`JSONB`) stores drink and pastry customization definitions, while `order_items` snapshots `product_name`, `unit_price_cents` (exact integer centavos), and `selected_options` (`JSONB`) immutably at purchase time. Domain foreign keys enforce `ON DELETE RESTRICT` (`ON DELETE CASCADE` applies only to `user_sessions`), and zero PostgreSQL sequences exist, avoiding sequence-sync complications under logical replication.

### A.3 ACID Transactions, Concurrency Control & Defense-in-Depth Security

Checkout writes execute atomically inside one Primary transaction governed by `SET LOCAL lock_timeout = '2s'`, `pg_advisory_xact_lock`, SHA-256 `request_hash` idempotency, server-side pricing (`extra="forbid"`), and sorted `SELECT ... FROM branch_stock ... ORDER BY product_slug FOR UPDATE` locking to eliminate overselling and circular deadlocks. Four least-privilege PostgreSQL roles (`coffee_app`, `coffee_readonly`, `jc_monitor`, `replicator`) strictly segregate write, read-replica, monitoring, and replication duties — with Replica A granting strictly read-only privileges to `coffee_readonly` and `jc_monitor`. Customer passwords use Argon2id hashing, authenticated sessions use `HttpOnly` SHA-256 cookies, guest receipts use zero-PII `X-Guest-Receipt-Token` headers, and LAN transport requires HTTPS plus `STOREFRONT_ORIGIN` verification.

### A.4 Gate 3 Scale, B-Tree Indexing & Verified Benchmark Evidence

Using Ralph's streaming `COPY ... FROM STDIN` loader (`--stage 1m`), Michell populated **3,000,556 core rows** (`1,000,005` `pickup_orders`, `1,950,066` `order_items`, `50,002` `users`, `120` `products`, `360` `branch_stock`, `3` `branches`, `0` integrity violations). Applying Michell's Migration `#2` (`20261218_0002` — creating `idx_pickup_orders_branch_created`, partial `idx_pickup_orders_user_created_id`, and `idx_order_items_product_slug` plus `ANALYZE`) delivered verified gains confirmed by JC's `compare --strict` (`Warnings: 0 (STRICT PASS)`, Server `192.168.1.38/32`):

| Benchmark Scenario | Before (`20261207_0001`) | After (`20261218_0002`) | Verified Speedup & Buffer Impact |
| --- | --- | --- | --- |
| **SQL 1a — User Orders Page 1** | `69.874 ms` (`23,828` pages) | `0.052 ms` (`28` pages) | **1,343× SQL** (`14.71×` RTT `83.60 -> 5.68 ms`), partial B-Tree `Index Scan`. |
| **SQL 1b — User Orders Page 2** | `92.417 ms` (`23,831` pages) | `0.172 ms` (`29` pages) | **537× SQL** (`19.69×` RTT `100.29 -> 5.09 ms`), keyset cursor `Index Scan`. |
| **SQL 2 — Branch 30d Recent** | `131.723 ms` (`23,817` pages) | `0.079 ms` (`55` pages) | **1,667× SQL** (`21.07×` RTT `136.48 -> 6.48 ms`), composite B-Tree `Index Scan`. |
| **SQL 3 — Branch 30d Revenue** | `307.352 ms` (`61,924` pages) | `319.026 ms` (`61,956` pages) | `0.98×` — honest selectivity tradeoff where Seq Scan + Hash Join beats index fetches. |
| **SQL 4 — Product Analytics** | `243.898 ms` (`61,905` pages) | `219.140 ms` (`38,139` pages) | `1.06×` via `Bitmap Index Scan`, cutting buffer I/O by 38.4%. |
| **SQL 5 — Branch Stock Control** | `0.099 ms` (`14` pages) | `0.101 ms` (`14` pages) | `Seq Scan -> Seq Scan` control on 360-row table. |
| **Locust 150-User HTTP (Page 1)** | Median `5,300 ms`, p95 `6,000 ms`, `685` reqs | Median `2,300 ms`, p95 `3,200 ms`, `1,476` reqs | **2.3× median speedup**, max `7,481 -> 3,600 ms`, `1,373 -> 2,950` total (`~61.5 req/s`, `0` errors); remaining queue shifted to single Uvicorn/TLS worker. |

### A.5 Gate 4–5 Replication, Failover & Disaster Recovery

Primary streams WAL changes across the 6 published tables (`coffee_pub`) to `sub_replica_a` and `sub_replica_b` at `0 B` lag. When Rei stopped Replica B mid-traffic, my HAProxy instance detected the outage inside its ~4-second `check inter 2s fall 2 rise 2` window (during which 6 honest transient `503`s occurred on dying pooled sockets cleanly evicted by `pool_pre_ping=True`), routed 100% of reads seamlessly to my local Replica A (`50/50 -> 100/0`), and restored exact `50/50` balancing once Replica B restarted and replayed buffered WAL to `0 B` lag. Independently, Rei's `coffee_db_backup_restore.ps1` verifies atomic `pg_dump -Fc` / `pg_restore -j 4` recovery with full column-hash fingerprinting and `0` integrity violations.

---

## Part B — Individual Role, Ownership, Deliverables & Technical Walkthrough

### B.1 Hardware Node, Network Allocation & Infrastructure Routing Scope

On **MacBook M2 (`192.168.1.105`)**, I own the **cross-platform macOS PostgreSQL 18.7 Replica A (`sub_replica_a`)**, the **HAProxy Layer-4 TCP read/write gateway (`:5433`, `:5434`, `:8404`)**, and the **offline PLDT FiberHome HG6245D static LAN addressing plan** (`192.168.1.0/24`, AP/client isolation disabled). MacBook M2 uniquely bridges the Windows-majority cluster with native Homebrew ARM64 binaries (`postgresql@18`, `haproxy`), proving true cross-OS interoperability in PostgreSQL 18 logical replication.

### B.2 Owned Files & Engineering Deliverables

| Path | Merged PR | Functional Responsibility |
| --- | --- | --- |
| `infra/haproxy/haproxy.cfg.template` | PR #46 | Production Layer-4 TCP HAProxy configuration defining `listen pg_write` (`:5433`), `listen pg_read` (`:5434`, `balance roundrobin`), and `listen stats` (`:8404/stats;csv`), with L4 `check inter 2s fall 2 rise 2` probes aligned to JC's `monitoring/collector.py`. |
| `infra/haproxy/verify_read_split.sh` | PR #46 | Unpooled Bash verification utility opening `N` fresh TCP connections to `:5434` as `coffee_readonly`, querying `inet_server_addr()`, and proving exact 50/50 alternating distribution across Replica A and Replica B. |
| `infra/haproxy/README.md` | PR #13, PR #46 | HAProxy Layer-4 routing design, connection pooling vs. new-connection behavior analysis, and read-distribution verification procedure. |
| `infra/replication/replica-a/setup_replica_a.sh` | PR #46 | Idempotent macOS Bash provisioning script validating Primary's 6-table `coffee_pub`, migrating empty `coffee_db` to `20261218_0002`, applying replica-mode roles (`setup_roles.sql -v node=replica`), creating `SUBSCRIPTION sub_replica_a`, and verifying sync. |
| `infra/replication/replica-a/verify_replica_a.sql` | PR #46 | Read-only subscriber health audit verifying Alembic revision, `sub_replica_a` worker status, 6-table sync completion, replica-only role privileges, and synchronized ~3.00M row counts. |
| `infra/replication/replica-a/README.md` & `replica-a-macos-plan.md` | PR #13, PR #46 | Apple Silicon Homebrew PostgreSQL 18 configuration guide (`listen_addresses`, `/32`-scoped `pg_hba.conf` with `scram-sha-256`, and offline LAN setup). |

### B.3 Operational Commands & Verification Procedures (MacBook M2 Terminal / Bash)

```bash
# 1. Confirm static offline LAN IP on MacBook M2 Wi-Fi adapter (192.168.1.105)
ipconfig getifaddr en0

# 2. Dry-run and provision macOS PostgreSQL 18 Replica A (sub_replica_a -> 192.168.1.38)
bash infra/replication/replica-a/setup_replica_a.sh --primary-host 192.168.1.38 --dry-run
bash infra/replication/replica-a/setup_replica_a.sh --primary-host 192.168.1.38

# 3. Verify Replica A synchronization, 6-table guard, and read-only role restrictions
/opt/homebrew/opt/postgresql@18/bin/psql -v ON_ERROR_STOP=1 -h localhost -p 5432 -d coffee_db \
    -f infra/replication/replica-a/verify_replica_a.sql

# 4. Validate and launch HAProxy (:5433 Write, :5434 Read, :8404 Stats)
haproxy -c -f /opt/homebrew/etc/haproxy.cfg
brew services restart haproxy

# 5. Prove exact 50/50 alternating round-robin read split across Replica A (.105) & Replica B (.104)
bash infra/haproxy/verify_read_split.sh --host 192.168.1.105 --port 5434 --count 12
```

### B.4 Specific Engineering Problems Solved & Edge Cases Handled

1. **Resolving HAProxy `option pgsql-check` Failures Under `scram-sha-256` (PR #46):** Initial templates using `option pgsql-check` caused PostgreSQL 18 nodes configured strictly with `scram-sha-256` to reject startup packets with Layer-7 `FATAL` errors unless insecure `trust` rules were opened. I replaced `pgsql-check` with pure **Layer-4 TCP health checks (`check inter 2s fall 2 rise 2`)**, keeping `scram-sha-256` authentication airtight across all three PostgreSQL nodes while delivering ~4-second failover detection.
2. **Eliminating Password Exposure in Shell Arguments (`psql` stdin `-v`):** During PR #46 code review, passing `replicator` passwords on the command line risked exposure in macOS `ps aux` process listings. I refactored `setup_replica_a.sh` to prompt silently and pass credentials cleanly via environment/stdin variables with explicit `unset PGPASSWORD` cleanup.
3. **Strict 6-Table Publication Guard Before Subscribing:** If Primary accidentally published `user_sessions` or `alembic_version`, subscribing would replicate ephemeral cookies or conflict on local migration tables. `setup_replica_a.sh` inspects Primary's publication table list first and aborts unless `coffee_pub` matches the exact 6 approved domain tables.
4. **Distinguishing Logical Subscribers Without `pg_is_in_recovery()`:** Because PostgreSQL logical subscribers run as writable primaries internally, `pg_is_in_recovery()` returns `f` on both Replica A and Replica B (unlike physical standbys). `verify_read_split.sh` therefore queries `host(inet_server_addr())` over 12 fresh unpooled connections, proving unequivocally that odd/even connections alternate between `192.168.1.105` and `192.168.1.104`.
5. **Aligning HAProxy Telemetry Names With JC's Monitoring Dashboard:** Naming the HAProxy blocks `pg_write` (`pg_primary`), `pg_read` (`replica_a`, `replica_b`), and `stats` (`/stats;csv` on `:8404`) matched JC's `monitoring/collector.py` (`parse_haproxy_csv`) seamlessly, allowing live 50/50 split and `50/50 -> 100/0 -> 50/50` failover charts to update automatically every 2 seconds.

### B.5 Five Core DBMS Concepts Mastered Through This Role

1. **Layer-4 TCP Load Balancing vs. Layer-7 SQL Routing:** Understanding that HAProxy in `mode tcp` routes **new TCP connections** rather than parsing individual SQL statements — which is why Menard's FastAPI must separate `WRITE_DATABASE_URL` (`:5433`) from `READ_DATABASE_URL` (`:5434`).
2. **Connection Pooling Interaction With Round-Robin Distribution:** Recognizing why persistent SQLAlchemy pools reuse already-established TCP sockets on whichever replica accepted the initial handshake, whereas unpooled tests (`verify_read_split.sh`) or multi-connection load demonstrate exact 50/50 balancing.
3. **Health-Check Tuning & Failover Convergence Time:** Balancing probe interval and thresholds (`check inter 2s fall 2 rise 2` -> ~4-second detection and ~4-second recovery) against false-positive flapping on wireless LANs, and accounting honestly for brief in-flight `503` errors during detection.
4. **Cross-Operating-System Logical Replication Interoperability:** Deploying PostgreSQL 18 logical replication from a Windows x64 Primary (Michell) to an Apple Silicon ARM64 macOS Subscriber (Diane) and proving that logical WAL decoding is architecture-independent (unlike physical binary WAL replication).
5. **Zero-Trust LAN Database Exposure (`pg_hba.conf` + `scram-sha-256`):** Restricting PostgreSQL `listen_addresses` and host-based authentication rules strictly to static team IPv4 addresses on an offline `/24` LAN with SCRAM-SHA-256 challenge-response authentication.

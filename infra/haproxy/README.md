# HAProxy Design & Read/Write Routing Plan (Gate 4 Blueprint)

> **Status:** Gate 0–1 design and planning document only. **HAProxy is NOT installed or running yet.** Per `AGENTS.md` and Issue #5, HAProxy installation and live configuration are deferred until **Gate 4** (after Gate 1 schema/API contracts are approved, `Windows 3 (Michell)` primary PostgreSQL is ready, and offline LAN connectivity is verified).
>
> **Owner:** Diane (`MacBook M2 (Diane)`) — Replica A, Local Networking & HAProxy  
> **Related Issue:** `#5` — MacOS PostgreSQL, Local Networking and HAProxy Preparation

---

## 1. Target Endpoint Architecture (Gate 4)

```text
Windows 1 (Menard): FastAPI Application
   │
   ├── Writes & critical reads (WRITE_DB_URL) ──> HAProxy Write TCP Endpoint (<HAPROXY_LAN_IP>:<WRITE_PORT>)
   │                                                    └──> Windows 3 (Michell): Primary PostgreSQL (<PRIMARY_IP>:5432)
   │
   └── Safe, lag-tolerant reads (READ_DB_URL) ──> HAProxy Read TCP Endpoint (<HAPROXY_LAN_IP>:<READ_PORT>)
                                                        ├──> MacBook M2 (Diane): Replica A (<REPLICA_A_IP>:5432)
                                                        └──> Windows 4 (Rei): Replica B (<REPLICA_B_IP>:5432)
```

* **All IP addresses and HAProxy port numbers above are placeholders** until Gate 4 router/DHCP verification completes.
* Never hardcode a subnet (such as `192.168.1.x`) into configs before verifying the actual router DHCP range.

---

## 2. Core DBMS & Proxy Principle: TCP Balancing vs. SQL Routing

**HAProxy does NOT inspect or route SQL statements (`SELECT` vs. `INSERT/UPDATE/DELETE`) by itself.**

In this architecture, HAProxy operates at **Layer 4 (`mode tcp`)**:
1. It exposes **two distinct TCP listeners**: one **write** port (forwarding exclusively to the Primary) and one **read** port (load-balancing across Replica A and Replica B).
2. Each incoming **new TCP connection** to the read port is forwarded as an opaque byte stream to one of the healthy replicas.
3. **Menard’s FastAPI backend** decides at the application layer which database URL (`WRITE_DB_URL` vs. `READ_DB_URL`) to use for each operation.

---

## 3. Proposed API Read vs. Critical-Read / Write Routing Contract

Because PostgreSQL **logical replication is asynchronous**, replicas can trail the primary by milliseconds (or longer under heavy write/network load). Routing decisions must protect data correctness:

| Operation Category | Examples (Coffee Shop & Bakehouse) | Target Endpoint | Why |
| :--- | :--- | :--- | :--- |
| **All Writes (`INSERT`/`UPDATE`/`DELETE`)** | Register/login updates, add/modify cart, checkout transaction, payment record, stock deduction, loyalty point grant | **Write Endpoint (Primary)** | Replicas are read-only subscribers; sequence states and writes belong only on Primary. |
| **Checkout-Critical Reads** | Stock/branch inventory check during checkout, reading order confirmation immediately after placing an order, reads inside a write transaction | **Write Endpoint (Primary)** | Asynchronous replication lag on replicas could return stale stock counts or miss a just-committed row (read-your-own-writes hazard). |
| **Lag-Tolerant Public / Browse Reads** | Product catalog listing, menu search/filter, branch directory, pastry/beverage details, past order history (non-immediate) | **Read Endpoint (Replicas A & B)** | Safe if slightly behind Primary by a few milliseconds; offloads read traffic from Primary. |
| **JC Monitoring / Benchmark Queries** | Direct SQL benchmark queries / read-only stats | Direct assigned read-only node connection (coordinated with Michell/JC) | Keeps benchmark baselines controlled and measurable separately from HAProxy pooling effects. |

*(Final endpoint mapping must align with the Gate 1 approved `site-docs/api-contract.md` once published.)*

---

## 4. Gate 4 Installation Notes (Do Not Run Before Gate 4)

HAProxy is intentionally **not** installed during Gate 0. When Gate 4 begins on `MacBook M2 (Diane)` (Apple Silicon):

```bash
# Gate 4 ONLY — install HAProxy via Homebrew
brew install haproxy
haproxy -v

# Validate configuration syntax before starting
haproxy -c -f /opt/homebrew/etc/haproxy.cfg

# Manage service (or run foreground during controlled demo tests)
brew services start haproxy
```

---

## 5. Proposed HAProxy Configuration Blueprint (Gate 4 Reference)

> **Warning:** Placeholder values only. Do **not** commit real passwords, credentials, or untested LAN IPs.

```haproxy
global
    log stdout format raw local0
    maxconn 256

defaults
    log     global
    mode    tcp
    option  tcplog
    option  dontlognull
    timeout connect 5s
    timeout client  60s
    timeout server  60s

# WRITE ENDPOINT: Primary PostgreSQL ONLY (Windows 3 - Michell)
listen pg_write
    bind <HAPROXY_LAN_IP>:<WRITE_PORT>
    mode tcp
    option pgsql-check user <HAPROXY_CHECK_USER>
    server pg_primary <PRIMARY_IP>:5432 check inter 3s fall 3 rise 2

# READ ENDPOINT: Logical Replicas ONLY (Diane Replica A + Rei Replica B)
listen pg_read
    bind <HAPROXY_LAN_IP>:<READ_PORT>
    mode tcp
    balance roundrobin
    option pgsql-check user <HAPROXY_CHECK_USER>
    server replica_a <REPLICA_A_IP>:5432 check inter 3s fall 3 rise 2
    server replica_b <REPLICA_B_IP>:5432 check inter 3s fall 3 rise 2
```

### Health Check & Security Notes
* **`option pgsql-check user <HAPROXY_CHECK_USER>`:** Sends a PostgreSQL startup packet to confirm PostgreSQL is actually accepting connections on port `5432` (stronger than a bare TCP port check).
* Create a **dedicated, least-privilege health-check database role** (non-superuser) on Primary and Replicas, with `pg_hba.conf` scoped strictly to `<HAPROXY_LAN_IP>` on the local LAN. Never put a superuser (`postgres`) password in `haproxy.cfg` or `trust` authentication across an entire open subnet.
* **Algorithm (`roundrobin` vs. `leastconn`):** `roundrobin` alternates *new* TCP connections across Replica A and Replica B cleanly for controlled demonstrations. `leastconn` is useful if connections have uneven lifetimes.
* **Stats visibility (optional for Gate 4 demo):** A `listen stats` block can be bound to `127.0.0.1:<STATS_PORT>` (or restricted LAN IP) to inspect live session counts per backend server without fabricating metrics.

---

## 6. How Connection Reuse & Replication Lag Affect Testing

1. **SQLAlchemy Connection Pooling Caveat:**
   * If FastAPI maintains a persistent pool (e.g., `pool_size=5`) of long-lived TCP connections to `<READ_PORT>`, HAProxy only routes each connection **once when it is opened**.
   * All subsequent HTTP read requests that reuse an already-open pooled connection will keep hitting the same replica until connections recycle or new connections are opened.
   * Result: Measuring **total query count** on a reused pool can look uneven (e.g., 100% on one replica if only 1 connection was opened). Both **new connection tests** and **pooled behavior** must be documented honestly.
2. **Replication Lag Caveat:**
   * An `INSERT` sent to `<WRITE_PORT>` does not guarantee immediate visibility on `<READ_PORT>`.
   * Read-distribution tests should query existing committed rows (or verify `pg_stat_subscription` / LSN catch-up first), while checkout logic must remain on `<WRITE_PORT>`.

---

## 7. Real Read-Distribution Verification Plan (Gate 4 Execution)

When Replica A, Replica B, Primary, and HAProxy are online on the verified LAN in Gate 4, run these checks and record exact observed outputs:

1. **Config & Health Verification:**
   * Run `haproxy -c -f <path-to-haproxy.cfg>` to verify valid syntax.
   * Confirm HAProxy health checks report `UP` for `pg_primary`, `replica_a`, and `replica_b`.
2. **New-Connection Distribution Test (Unpooled):**
   * From `Windows 1 (Menard)` (or test client on LAN), open `N` separate short-lived TCP connections (e.g., 10–20 sequential `psql` invocations or a Python script with pooling disabled / `NullPool`) to `<HAPROXY_LAN_IP>:<READ_PORT>` running a read-only query such as:
     ```sql
     SELECT inet_server_addr(), pg_is_in_recovery();
     ```
   * Note: For logical subscribers, `pg_is_in_recovery()` returns `f` (unlike physical standby replicas!), so `inet_server_addr()` (or node-specific connection/stats counters like `pg_stat_activity` / HAProxy `scur` & `stot`) distinguishes Replica A (`MacBook M2`) from Replica B (`Windows 4`).
   * Verify `stot` (total sessions) increments across **both** `replica_a` and `replica_b`.
3. **Connection-Pool Reuse Observation:**
   * Enable FastAPI's normal connection pool against `<READ_PORT>`, send Locust or `curl` read traffic, and record how `scur` (current sessions) / `stot` distribute across `replica_a` and `replica_b` when connections are reused vs. when concurrency exceeds pool idle connections.
4. **Write & Critical-Read Isolation Verification:**
   * Execute a sample checkout transaction from FastAPI and inspect `pg_stat_activity` / HAProxy session counters to confirm writes and checkout stock checks hit `pg_primary` only, and confirm replicas reject any attempted write from the read-only application role.
5. **Graceful Replica Stop Test:**
   * Temporarily stop Replica A (or Replica B), verify HAProxy marks it `DOWN` within ~9s (`inter 3s` × `fall 3`) and routes new read connections to the remaining healthy replica, then restart and confirm recovery (`rise 2`).

# Distributed Coffee Shop & Bakehouse Database Management System (`kro.`)

## Group Final Technical Documentation

| Field | Specification |
| --- | --- |
| **Project Title** | Locally Hosted Distributed Coffee Shop & Bakehouse DBMS (`kro.`) |
| **Database Engine** | PostgreSQL 18.7 (Primary + Two WAL Logical Replicas, 100% On-Premises) |
| **Deployment Topology** | Six-Laptop Offline Local Area Network (PLDT FiberHome HG6245D, `192.168.1.0/24`) |
| **Schema Revision** | Option B Seven-Table Architecture (`Alembic 20261207_0001` -> `20261218_0002`) |
| **Dataset Scale** | 3,000,556 Verified Relational Rows (`1,000,005` Pickup Orders, `1,950,066` Order Items) |
| **Milestone Status** | Gates 0 through 5 Verified (Zero Cloud Databases, Zero Simulated Metrics) |
| **Date** | December 19, 2026 |

### Project Team and Hardware Ownership

| Member | Hardware Node | Locked Static IP | Primary System Ownership |
| --- | --- | --- | --- |
| **Menard** | Windows 1 | `192.168.1.36` | FastAPI Backend, Authentication & Checkout Security, Storefront Hosting, Gate 4 Read/Write Pool Routing, LAN HTTPS (`:8443`) |
| **JC** | Windows 2 | `192.168.1.102` | Project Lead, SQL Workload Design, Read-Only Benchmark Runner (`run_sql_benchmarks.py` / `compare --strict`), Standalone Live Monitoring Dashboard (`:8050`) |
| **Michell** | Windows 3 | `192.168.1.38` | Primary PostgreSQL 18 (`:5432`), Option B 7-Table Schema (`schema/models.py`), Alembic Migrations `#1` & `#2`, 4 Least-Privilege Roles, 1M Bulk Loading, Logical Publication `coffee_pub` |
| **Rei** | Windows 4 | `192.168.1.104` | PostgreSQL 18 Replica B (`:5432`, `sub_replica_b`), Atomic Backup/Restore & Hash-Fingerprint Verification, Live Failover Execution, Cross-PR Live PG 18 QA |
| **Diane** | MacBook M2 | `192.168.1.105` | PostgreSQL 18 Replica A (`:5432`, `sub_replica_a`), Offline Static PLDT LAN Networking, HAProxy Layer-4 TCP Split (`:5433` Write / `:5434` Read / `:8404` Stats) |
| **Ralph** | Chromebook | `192.168.1.106` | 120-Product Offline `kro.` Storefront (`frontend/`), Deterministic `COPY` Synthetic Order Generator (`scripts/data/`), Locust HTTP Load Testing (`benchmarks/locust/`), Team DBMS Academy & Defense Playbook |

---

## 1. Executive Summary & Project Objectives

The `kro.` Distributed Coffee Shop & Bakehouse Database Management System is an end-to-end, locally hosted distributed database application engineered by a six-member team to demonstrate real relational database bottlenecks, scientifically controlled query optimizations, high-availability read scaling, failover resilience, and verifiable disaster recovery. In strict compliance with course requirements, the entire production topology operates on six physical laptops interconnected over a dedicated offline local area network with zero cloud-hosted database services, zero managed identity providers, and zero external content delivery dependencies.

A foundational methodological principle of this project is empirical honesty. Every performance claim reported in this documentation was measured against genuine PostgreSQL 18.7 query plans (`EXPLAIN (ANALYZE, BUFFERS)`), kernel-level TCP connection counts, PostgreSQL system catalogs (`pg_stat_statements`, `pg_stat_replication`, `pg_stat_subscription`), and multi-user HTTP load traces collected over the live LAN. No artificial `sleep()` delays, placeholder benchmarks, or fabricated dashboard telemetry were permitted at any stage.

The project fulfills five core engineering objectives aligned across Milestone Gates 0 through 5:

1. **Disciplined Relational Design (Gate 1):** Establish a unified, team-reviewed seven-table relational schema (Option B) featuring controlled denormalization via PostgreSQL `JSONB`, immutable receipt snapshots, integer centavo accounting, explicit `CHECK` and foreign-key constraints, and versioned Alembic migrations.
2. **ACID Transactional Application & Defense-in-Depth Security (Gate 2):** Build a FastAPI backend and 120-product offline storefront backed by PostgreSQL 18 with row-level inventory locking (`SELECT ... FOR UPDATE`), retry idempotency, server-side pricing, Argon2id password hashing, `HttpOnly` SHA-256 sessions, zero-PII guest receipt tokens, and four least-privilege database roles.
3. **Repeatable Large-Scale Bottleneck & Optimization Proof (Gate 3):** Stream 3.00 million synthetic coffee-shop records into PostgreSQL via `COPY ... FROM STDIN`, measure unindexed sequential-scan baselines at both the SQL and 150-user HTTP layers, apply three targeted composite and partial B-Tree indexes via Alembic Migration `#2` (`20261218_0002`), and verify exact speedups and selectivity tradeoffs under `--strict` comparison rules.
4. **Offline Distributed Read Scaling & Live Observability (Gate 4):** Configure PostgreSQL 18 Write-Ahead Log (WAL) logical replication from one Primary node to two read-only subscriber replicas, deploy Layer-4 TCP read/write routing through HAProxy, wire dual connection pools in FastAPI, and monitor all nodes in real time through a zero-Node standalone operations dashboard.
5. **Failover Continuity & Verifiable Disaster Recovery (Gate 5):** Prove live automatic failover when Replica B is stopped mid-traffic, verify WAL slot retention and automatic replay to `0 B` lag upon recovery, and prove atomic backup/restore fidelity using compressed `pg_dump -Fc`, parallel `pg_restore -j 4`, and full column-hash fingerprinting.

---

## 2. Complete 6-Laptop Distributed Architecture & Network Topology

All six team laptops communicate over a dedicated offline wireless local area network anchored by a PLDT FiberHome HG6245D router (with internet uplink disconnected and AP/client isolation disabled). Every laptop is assigned a static IPv4 reservation inside the `/24` private subnet (`255.255.255.0`, default gateway `192.168.1.1`) so TLS certificates, `pg_hba.conf` host rules, HAProxy backend definitions, and monitoring targets remain stable throughout benchmarking and live defense.

### 2.1 Logical & Physical Topology Diagram

```text
+-----------------------------------------------------------------------------+
|                OFFLINE PLDT FIBERHOME HG6245D LOCAL AREA NETWORK            |
|           Subnet: 192.168.1.0/24 | Mask: 255.255.255.0 | GW: 192.168.1.1   |
+-----------------------------------------------------------------------------+

   [Ralph - Chromebook | 192.168.1.106]
   Locust HTTP Load Generator & Browser Storefront Client
                    |
                    |  HTTPS :8443 (TLS + STOREFRONT_ORIGIN Guard)
                    v
   [Menard - Windows 1 | 192.168.1.36]
   Uvicorn + FastAPI Application Server + Offline kro. Storefront
          |                                           |
          | WRITE Pool (coffee_app)                   | READ Pool (coffee_readonly)
          | Auth, Checkout, Receipts, History         | GET /api/v1/catalog (RO Tx)
          v                                           v
   +------------------------------------------------------------------+
   |             [Diane - MacBook M2 | 192.168.1.105]                 |
   |  HAProxy Layer-4 TCP Router (check inter 2s fall 2 rise 2)       |
   |   - :5433 pg_write -> pg_primary (192.168.1.38:5432)             |
   |   - :5434 pg_read  -> balance roundrobin (Replica A + Replica B) |
   |   - :8404 stats    -> /stats;csv (polled by JC Monitor)          |
   +---------------+----------------------------------+---------------+
                   |                                  |
                   | :5432 (Write)                    +-------------------+
                   v                                  |                   |
   [Michell - Windows 3 | 192.168.1.38]               v                   v
   Primary PostgreSQL 18.7 (:5432)        [Diane - MacBook M2]   [Rei - Windows 4]
   - 7 Option B Tables (incl. sessions)   [192.168.1.105:5432]   [192.168.1.104:5432]
   - PUBLICATION coffee_pub (6 tables)    Replica A (PG 18.7)    Replica B (PG 18.7)
   - Alembic DDL & 1M COPY Bulk Load      SUBSCRIPTION:          SUBSCRIPTION:
          |                      |         sub_replica_a          sub_replica_b
          +==== WAL Stream =====>+         (Read-Only App)        (Read-Only App)
          +==== WAL Stream =====================================>+  + pg_dump/restore
                                                                    + Failover Target

   [JC - Windows 2 | 192.168.1.102]
   - Live Operations Dashboard (http://192.168.1.102:8050)
   - Polls Primary, Replica A, Replica B via read-only `jc_monitor` (`pg_monitor`)
   - Polls HAProxy http://192.168.1.105:8404/stats;csv & optional psutil node agents
   - Executes Gate 3 SQL Benchmarks (`run_sql_benchmarks.py` & `compare --strict`)
```

### 2.2 Locked Static PLDT Offline LAN IP Assignment Table

| Static IPv4 | Member & Laptop | Operating System | Bound Services & Ports | Architectural Responsibility |
| --- | --- | --- | --- | --- |
| `192.168.1.36` | Menard — Windows 1 | Windows 11 | HTTPS `:8443` (FastAPI + Storefront) | Application tier, ACID checkout orchestration, dual DB pool routing |
| `192.168.1.38` | Michell — Windows 3 | Windows 11 | PostgreSQL 18 `:5432` | Authoritative Primary database, DDL migrations, WAL `coffee_pub` publisher |
| `192.168.1.102` | JC — Windows 2 | Windows 11 | HTTP `:8050` (Monitor Dashboard) | Project Lead, SQL benchmark runner, real-time read-only cluster monitor |
| `192.168.1.104` | Rei — Windows 4 | Windows 11 | PostgreSQL 18 `:5432` | Logical Replica B (`sub_replica_b`), `pg_dump`/`pg_restore` verification, failover node |
| `192.168.1.105` | Diane — MacBook M2 | macOS (Apple Silicon) | PostgreSQL 18 `:5432`; HAProxy `:5433` W, `:5434` R, `:8404` Stats | Logical Replica A (`sub_replica_a`), HAProxy Layer-4 router, offline LAN configuration |
| `192.168.1.106` | Ralph — Chromebook | Linux (Crostini) | Client / Locust CLI | Storefront development, synthetic generator authoring, Locust HTTP load generation |

*Network Parameters:* Subnet Mask `255.255.255.0` (`/24`), Default Gateway `192.168.1.1`. Host firewalls on Windows nodes permit inbound traffic on `:5432`, `:8443`, and `:8050` strictly from the private LAN scope, while PostgreSQL `pg_hba.conf` enforces `scram-sha-256` authentication with zero `trust` rules.

### 2.3 Application-Level Read/Write Split Policy

Because HAProxy operates at Layer 4 (TCP) rather than inspecting SQL statements, the FastAPI application tier explicitly separates traffic into two SQLAlchemy connection pools:

- **Write & Critical-Read Pool (`WRITE_DATABASE_URL` -> `192.168.1.105:5433` -> Primary, role `coffee_app`):** Handles user registration, login/logout, session cookie validation, transactional pickup checkout (`POST /api/v1/orders`), immediate receipt lookups (`GET /api/v1/orders/{order_id}`), and customer order history (`GET /api/v1/me/orders`). Routing post-checkout reads to the Primary prevents read-after-write anomalies caused by asynchronous replication lag and protects `user_sessions`, which is intentionally excluded from replication.
- **Read-Replica Pool (`READ_DATABASE_URL` -> `192.168.1.105:5434` -> Replicas A & B, role `coffee_readonly`):** Enforces `default_transaction_read_only=on` on every session and serves catalog read traffic (`GET /api/v1/catalog`), offloading high-frequency menu browsing across both subscribers.

---

## 3. Technology Stack & Tool Descriptions

Each component in the `kro.` stack was selected to align with local-only execution constraints, standard relational engineering practices, and low-footprint reproducibility across Windows, macOS, and Linux laptops.

| Technology / Tool | General Technical Definition | Specific Role in the `kro.` DBMS Project |
| --- | --- | --- |
| **PostgreSQL 18.7** | Open-source object-relational database management system supporting MVCC, ACID transactions, B-Tree/GIN indexing, JSONB, and logical WAL streaming. | Core database engine deployed uniformly across Primary (Windows 3), Replica A (MacBook M2), and Replica B (Windows 4). |
| **Python (3.11–3.13)** | High-level interpreted programming language widely used for web services, database tooling, and systems automation. | Unified runtime for FastAPI backend, Alembic migrations, `COPY` synthetic generator, Locust load runner, storefront build script, and monitoring server inside isolated `.venv` environments. |
| **FastAPI** | High-performance Python ASGI web framework providing typed request routing, dependency injection, and OpenAPI schema generation. | Serves the offline storefront HTML and REST endpoints (`/api/v1/catalog`, `/api/v1/auth/*`, `/api/v1/orders`, `/api/v1/me/orders`, `/health`, `/api/v1/health`) on Windows 1. |
| **Uvicorn** | Lightweight Python ASGI HTTP/HTTPS server built on `uvloop`/`h11` supporting native TLS termination. | Hosts FastAPI over LAN HTTPS (`https://192.168.1.36:8443`) using a local self-signed LAN certificate for secure cross-laptop cookie transport. |
| **SQLAlchemy 2.x** | Python SQL toolkit and Object-Relational Mapper offering explicit Core SQL construction, connection pooling, and declarative metadata. | Defines Option B models (`schema/models.py`), executes parameterized Core SQL queries, manages dual read/write pools with `pool_pre_ping=True`, and enforces `statement_timeout=5s`. |
| **psycopg 3 (`psycopg[binary]`)** | Modern PostgreSQL database adapter for Python supporting native `COPY ... FROM STDIN`, libpq parameter binding, and typed error classes. | Underlying DBAPI driver for FastAPI, Alembic, JC's benchmark runner (`prepare_threshold=None`), JC's live dashboard collector, and Ralph's streaming 1M `COPY` loader. |
| **Alembic** | Database schema migration engine paired with SQLAlchemy metadata for deterministic, versioned DDL upgrades and downgrades. | Versions Option B DDL (`20261207_0001_initial_pickup_schema.py`) and Gate 3 B-Tree indexes (`20261218_0002_gate3_indexes.py`) independently on Primary and every Replica. |
| **Pydantic v2** | Data validation and serialization library using Python type annotations with strict schema enforcement. | Validates request payloads in `backend/auth.py` and `backend/orders.py` with `ConfigDict(extra="forbid")`, rejecting client-injected prices, totals, or spoofed user IDs (`422`). |
| **Argon2id (`argon2-cffi`)** | Memory-hard password hashing algorithm (PHC winner) resistant to GPU and ASIC brute-force cracking. | Hashes local customer passwords (`time_cost=2`, `memory_cost=19456`, `parallelism=1`) and verifies credentials alongside a constant-work `dummy_hash` to mitigate email enumeration. |
| **SHA-256 (`hashlib`)** | Cryptographic 256-bit one-way hash function producing deterministic 64-character hexadecimal digests. | Hashes session cookie tokens (`user_sessions.token_hash`), guest receipt tokens (`guest_receipt_token_hash`), and canonical checkout payloads (`request_hash`) so raw secrets are never persisted. |
| **PostgreSQL `JSONB`** | Binary-decomposed JSON storage type in PostgreSQL supporting structural validation and key/operator queries (`?`, `->>`). | Stores per-product customization definitions (`products.options_json`, `presentation`) and immutable purchase-time selections (`order_items.selected_options`) without over-normalized option lookup tables. |
| **Locust** | Python-based distributed HTTP load-testing framework modeling concurrent user behaviors and capturing latency percentiles. | Generates controlled read and transactional checkout workloads from Ralph's Chromebook (`benchmarks/locust/locustfile.py`) to verify end-to-end Gate 3 and Gate 4 latency and throughput. |
| **HAProxy** | Industry-standard high-availability TCP/HTTP proxy and load balancer with active backend health checking and CSV telemetry. | Runs on Diane's MacBook M2 (`:5433` write, `:5434` round-robin read, `:8404/stats;csv`) using L4 TCP probes (`check inter 2s fall 2 rise 2`) compatible with `scram-sha-256`. |
| **WAL Logical Replication** | PostgreSQL publish/subscribe streaming mechanism decoding Write-Ahead Log records into row-level `INSERT`/`UPDATE`/`DELETE` changes. | Streams the 6 core domain tables (`coffee_pub`) from Michell's Primary to Diane (`sub_replica_a`) and Rei (`sub_replica_b`) at sub-second latency while isolating Primary-only `user_sessions`. |
| **`psutil`** | Cross-platform Python system instrumentation library exposing real CPU, memory, disk I/O, and network counters. | Powers `monitoring/node_agent.py` to stream real hardware deltas alongside PostgreSQL internals on JC's monitoring dashboard. |
| **`pg_dump` / `pg_restore`** | Native PostgreSQL logical backup and parallel archive restoration utilities using consistent repeatable-read snapshots. | Used by Rei's `infra/backup/coffee_db_backup_restore.ps1` (`-Fc` compressed archive and `-j 4` parallel restore) for atomic backup and disaster-recovery verification. |

---

## 4. Database Schema & ERD Design (Option B — 7 Tables & Controlled Denormalization)

### 4.1 Architectural Rationale: Why 7 Tables Instead of 10

During Gate 1 schema review (Issue #3 and Issue #15), an initial ten-table normalized proposal separated categories, option groups, option choices, product-option mappings, and order-item options into five dedicated lookup and junction tables (`categories`, `option_groups`, `option_choices`, `product_option_groups`, and `order_item_options`). Following explicit faculty guidance to avoid excessive 2NF–5NF over-normalization where relational rigidity degrades OLTP readability and join performance, the team adopted **Option B: seven relational tables** consisting of six core replicated domain tables and one Primary-only authentication session table.

Option B applies controlled denormalization in three deliberate places:

1. **`JSONB` Customization Metadata (`products.options_json` and `order_items.selected_options`):** Rather than performing four-way joins across option-group junction tables on every catalog browse and receipt render, allowed drink and pastry customizations (size, temperature, milk, ice, syrup, warming) and centavo surcharges live in `products.options_json`, while each purchased line stores its resolved labels in `order_items.selected_options`. PostgreSQL enforces `jsonb_typeof(...) = 'object'`, while FastAPI strictly validates every index against the live product schema before insert.
2. **Flat Category Attribute (`products.category`):** Storing category identifiers (`coffee`, `matcha-series`, `non-coffee`, `frappes`, `bakehouse`) directly on `products` eliminates a redundant lookup join during catalog filtering while enforcing non-empty text via a `CHECK` constraint.
3. **Immutable Receipt Snapshots (`order_items.product_name`, `unit_price_cents`, `selected_options`):** Copying product names, computed unit prices, and selected option labels into `order_items` at checkout time guarantees historical auditability: later menu renames or price adjustments never corrupt past customer receipts.

### 4.2 Entity-Relationship Diagram (Option B)

```text
+-----------------------+              +---------------------------+
|         users         |              |       user_sessions       |
|   [Replicated: YES]   |1           0*|   [PRIMARY-ONLY: NO REPL] |
+-----------------------+--------------+---------------------------+
| PK user_id (UUID)     |   CASCADE    | PK session_id (UUID)      |
| UQ email (TEXT)       |              | FK user_id -> users       |
|    password_hash      |              | UQ token_hash (64 hex)    |
|    full_name          |              |    expires_at (> created) |
|    is_synthetic       |              |    created_at             |
|    created_at         |              +---------------------------+
+-----------+-----------+
            | 0..1 (nullable user_id supports Guest Checkout)
            | RESTRICT
            v 0..*
+-------------------------------+      +---------------------------+
|         pickup_orders         |0..* 1|         branches          |
|       [Replicated: YES]       +------+     [Replicated: YES]     |
+-------------------------------+RESTR.+---------------------------+
| PK order_id (UUID)            |      | PK branch_code (TEXT)     |
|    request_hash (64 hex)      |      |    name (TEXT)            |
| FK user_id -> users (NULL OK) |      | UQ position (SMALLINT>=0) |
|    guest_receipt_token_hash   |      +-------------+-------------+
| FK branch_code -> branches    |                    | 1
|    pickup_at (>= created_at)  |                    | RESTRICT
|    total_cents (BIGINT > 0)   |                    v 0..*
|    is_synthetic (BOOL)        |      +---------------------------+
|    created_at (TIMESTAMPTZ)   |      |       branch_stock        |
+---------------+---------------+      |     [Replicated: YES]     |
                | 1                    +---------------------------+
                | RESTRICT             | PK,FK branch_code         |
                v 1..*                 | PK,FK product_slug        |
+-------------------------------+      |    quantity (INT >= 0)    |
|          order_items          |      +-------------+-------------+
|       [Replicated: YES]       |                    ^ 0..*
+-------------------------------+                    | RESTRICT
| PK,FK order_id -> pickup_ord. |                    | 1
| PK    line_number (SMALLINT)  |      +---------------------------+
| FK    product_slug -> products+----->|         products          |
|       product_name (snapshot) |RESTR.|     [Replicated: YES]     |
|       quantity (1..12)        |      +---------------------------+
|       unit_price_cents (> 0)  |      | PK product_slug (TEXT)    |
|       selected_options (JSONB)|      |    category (TEXT)        |
+-------------------------------+      | UQ position (SMALLINT>=0) |
                                       |    name (TEXT)            |
                                       |    price_cents (INT > 0)  |
                                       |    options_json (JSONB)   |
                                       |    presentation (JSONB)   |
                                       +---------------------------+
```

### 4.3 Complete Verified Table, Column, Key & Constraint Specification

All monetary amounts use exact integer centavos (`price_cents`, `unit_price_cents`, `total_cents`; e.g., `15500` = PHP 155.00) to avoid IEEE-754 floating-point rounding anomalies. Every table declares an explicit primary key and uses zero PostgreSQL sequences (`UUID` / natural keys / composite line numbers), eliminating sequence-synchronization hazards under logical replication.

| Table | Replication Scope | Primary Key | Foreign Keys & Delete Policy | Columns, Data Types & Verified `CHECK` / `UNIQUE` Constraints |
| --- | --- | --- | --- | --- |
| **`users`** | Published (`coffee_pub`) | `user_id` (`UUID`) | None | `email` (`TEXT`, `UNIQUE`, `length(trim(email)) > 0`); `password_hash` (`TEXT`, `length >= 20`); `full_name` (`TEXT`, `length(trim(full_name)) > 0`); `is_synthetic` (`BOOLEAN DEFAULT false`); `created_at` (`TIMESTAMPTZ DEFAULT now()`). |
| **`user_sessions`** | **Primary-Only (Excluded)** | `session_id` (`UUID`) | `user_id -> users.user_id` (`ON DELETE CASCADE`) | `token_hash` (`TEXT`, `UNIQUE`, `length(token_hash) = 64`); `expires_at` (`TIMESTAMPTZ`, `expires_at > created_at`); `created_at` (`TIMESTAMPTZ DEFAULT now()`). |
| **`branches`** | Published (`coffee_pub`) | `branch_code` (`TEXT`) | None | Locked 3 pickup branches: `'sta-mesa'`, `'valenzuela'`, `'quezon-city'`. `name` (`TEXT NOT NULL`); `position` (`SMALLINT`, `UNIQUE`, `position >= 0`). |
| **`products`** | Published (`coffee_pub`) | `product_slug` (`TEXT`) | None | `category` (`TEXT`, `length(trim(category)) > 0`); `position` (`SMALLINT`, `UNIQUE`, `position >= 0`); `name` (`TEXT NOT NULL`); `price_cents` (`INTEGER`, `price_cents > 0`); `options_json` (`JSONB`, `jsonb_typeof = 'object'`); `presentation` (`JSONB`, `jsonb_typeof = 'object'`). |
| **`branch_stock`** | Published (`coffee_pub`) | `(branch_code, product_slug)` | `branch_code -> branches` (`RESTRICT`); `product_slug -> products` (`RESTRICT`) | `quantity` (`INTEGER NOT NULL`, `quantity >= 0`). Composite PK creates a covering B-Tree index supporting deterministic row locking per branch. |
| **`pickup_orders`** | Published (`coffee_pub`) | `order_id` (`UUID`) | `user_id -> users` (`RESTRICT`, nullable); `branch_code -> branches` (`RESTRICT`) | `request_hash` (`TEXT`, `length = 64`); `guest_receipt_token_hash` (`TEXT NULL`, `IS NULL OR length = 64`); `pickup_at` (`TIMESTAMPTZ`, `pickup_at >= created_at`); `total_cents` (`BIGINT`, `total_cents > 0`); `is_synthetic` (`BOOLEAN DEFAULT false`); `created_at` (`TIMESTAMPTZ DEFAULT now()`). |
| **`order_items`** | Published (`coffee_pub`) | `(order_id, line_number)` | `order_id -> pickup_orders` (`RESTRICT`); `product_slug -> products` (`RESTRICT`) | `line_number` (`SMALLINT`, `line_number >= 1`); `product_name` (`TEXT NOT NULL`); `quantity` (`SMALLINT`, `quantity BETWEEN 1 AND 12`); `unit_price_cents` (`INTEGER`, `unit_price_cents > 0`); `selected_options` (`JSONB`, `jsonb_typeof = 'object'`). |

### 4.4 Referential Integrity & Single-Clock Design Rules

- **`ON DELETE RESTRICT` vs. `ON DELETE CASCADE`:** Every domain and financial-history foreign key (`branch_stock`, `pickup_orders`, `order_items`) enforces `ON DELETE RESTRICT`, making it structurally impossible to purge a branch, menu product, customer with order history, or order header while dependent receipts exist. Only the ephemeral `user_sessions` table uses `ON DELETE CASCADE` so removing an unused account automatically clears transient session tokens.
- **Single-Clock `pickup_at >= created_at` Enforcement:** During LAN checkout, subtle clock skew between Windows 1 (FastAPI) and Windows 3 (Primary PostgreSQL) could cause an ASAP order (`slot = "asap"`) priced with Python's clock to fail `CHECK (pickup_at >= created_at)`. `schema.models.pickup_order_timestamps(slot_minutes)` resolves this at the SQL expression level by computing both `created_at = now()` and `pickup_at = now() + make_interval(mins => :slot_minutes)` from Primary PostgreSQL's single transaction clock (`transaction_timestamp()`).

---

## 5. Transaction Integrity, Concurrency Control & Security

### 5.1 ACID Checkout, Deterministic Locking & Retry Idempotency

Every pickup order submitted to `POST /api/v1/orders` executes inside a single PostgreSQL ACID transaction (`with database(request).begin() as conn:`) using a strict seven-step concurrency protocol designed to eliminate overselling, circular deadlocks, and duplicate charges during network retries:

1. **Bounded Lock Wait:** Executes `SET LOCAL lock_timeout = '2s'` (in addition to the engine-wide `statement_timeout=5s`). Contended transactions fail fast with HTTP `503` and `Retry-After: 1` rather than piling up database connections.
2. **Per-UUID Advisory Serialization:** Acquires `SELECT pg_advisory_xact_lock(hashtextextended(CAST(:order_id AS text), 0))` to serialize simultaneous client retries sharing the same idempotent `order_id` UUID before inspecting existing receipts.
3. **Idempotent Retry Verification:** Queries `pickup_orders` by `order_id`. If found, FastAPI authorizes ownership (matching `user_id` or constant-time `hmac.compare_digest` on `guest_receipt_token_hash`) and compares `request_hash` (SHA-256 of canonical payload JSON excluding `order_id`). Identical retries return the saved receipt without re-debiting stock; mismatched payloads return HTTP `409`; unauthorized callers receive a generic HTTP `404` to prevent order enumeration.
4. **Server-Side Pricing & Strict Validation:** Pydantic v2 models (`Checkout`, `CartLine`) enforce `ConfigDict(extra="forbid")`, rejecting client-supplied prices, totals, or user IDs (`422`). FastAPI fetches authoritative `products.price_cents` and `options_json` surcharges from PostgreSQL, enforces product rules (such as prohibiting `ice` when `temperature == "Hot"`), and computes `total_cents` server-side before inserting the append-only order header (`ON CONFLICT (order_id) DO NOTHING`).
5. **Deterministic Sorted Row Locking (`FOR UPDATE`):** In `_lock_and_deduct`, cart quantities are aggregated by `product_slug`, and inventory rows are locked in ascending lexicographical order:
   ```sql
   SELECT product_slug, quantity
   FROM branch_stock
   WHERE branch_code = :branch AND product_slug IN (:slugs)
   ORDER BY product_slug
   FOR UPDATE;
   ```
   Acquiring row-level exclusive locks in a globally consistent sorted order eliminates circular wait conditions (Coffman deadlock prevention) when two concurrent buyers purchase overlapping items (e.g., Buyer A requests Latte then Croissant while Buyer B requests Croissant then Latte). Competing transactions wait briefly, observe the committed post-debit quantity, and reject with HTTP `409 Insufficient stock` if inventory falls short — guaranteeing zero negative stock alongside the database `CHECK (quantity >= 0)` constraint.
6. **Atomic Multi-Table Commit:** Stock deductions (`UPDATE branch_stock SET quantity = quantity - :qty`), header insert (`pickup_orders`), and snapshot line inserts (`order_items`) commit atomically or roll back completely as one unit.

### 5.2 Four Least-Privilege PostgreSQL Roles

Implemented idempotently in `schema/scripts/setup_roles.sql` (and verified by 26 Primary / 15 Replica automated checks in `schema/scripts/verify_roles.sql`), the database enforces strict separation of duties and revokes default `PUBLIC` access on database, schema, and tables:

| Role | Superuser | Scope (Primary / Replica) | Exact Privileges & Security Boundaries |
| --- | --- | --- | --- |
| **`coffee_app`** | No | Primary Only (`:5433` via HAProxy) | `SELECT` on `branches`, `products`; `SELECT, UPDATE (quantity)` column-level grant on `branch_stock`; `SELECT, INSERT` on `users`, `pickup_orders`, `order_items` (append-only receipts); `SELECT, INSERT, DELETE` on `user_sessions`. Cannot `DROP`/`ALTER` tables or update committed receipts. |
| **`coffee_readonly`** | No | Primary & Both Replicas (`:5434` Read Pool) | `SELECT` on `branches`, `products`, `branch_stock`, `pickup_orders`, `order_items`; column-restricted `SELECT (user_id, email, full_name, is_synthetic, created_at)` on `users`. Explicitly **denied** `users.password_hash`, `user_sessions`, and all writes. |
| **`jc_monitor`** | No (`pg_monitor` member) | Primary & Both Replicas (JC Dashboard & Benchmarks) | Membership in `pg_monitor` (enabling `pg_stat_statements`, `pg_stat_replication`, `pg_replication_slots`, `pg_stat_subscription` visibility) + read-only `SELECT` on domain tables & `alembic_version`, plus column-restricted `SELECT (user_id, is_synthetic, created_at)` on `users`. Explicitly **denied** `email`, `password_hash`, `user_sessions`, and all writes. |
| **`replicator`** | No (`REPLICATION`) | Primary Only (WAL Subscribers) | `LOGIN REPLICATION` + `SELECT` strictly on the 6 published tables (`users`, `branches`, `products`, `branch_stock`, `pickup_orders`, `order_items`) for initial table-sync `COPY`. Explicitly **denied** `user_sessions` and `alembic_version`. |

### 5.3 Application & Transport Security Controls

- **Password Security:** Local accounts hash passwords with **Argon2id** (`time_cost=2`, `memory_cost=19456` KiB, `parallelism=1`). Failed logins on nonexistent emails still verify against a precomputed `dummy_hash` to equalize response timing, and an in-memory per-IP `AuthLimiter` throttles login/registration bursts to 20 attempts per 60 seconds (`HTTP 429`).
- **Session Cookies & CSRF Origin Defense:** Authenticated sessions issue a random token stored client-side in an `HttpOnly`, `SameSite=Lax`, `Secure` (over HTTPS) cookie named `kro_session` (12-hour TTL), while PostgreSQL persists only its 64-character SHA-256 `token_hash` inside Primary-only `user_sessions`. Mutating routes enforce `require_storefront_origin`, validating both `Origin == STOREFRONT_ORIGIN` and `Sec-Fetch-Site == same-origin`.
- **Zero-PII Guest Receipt Authorization:** Guest buyers generate a 32-byte random base64url token client-side and transmit it strictly in the `X-Guest-Receipt-Token` HTTP header (never in URLs or server logs). PostgreSQL stores only its SHA-256 hex digest in `pickup_orders.guest_receipt_token_hash`, allowing private receipt retrieval and safe retry without collecting guest emails or phone numbers.
- **LAN HTTPS & Cache Protection:** `require_private_transport` blocks plain HTTP on all account, order, and history routes outside loopback (`127.0.0.1`), enforcing LAN TLS on `https://192.168.1.36:8443`. HTTP middleware appends `Cache-Control: no-store` to `/api/v1/auth/*`, `/api/v1/orders*`, and `/api/v1/me/*`.

---

## 6. Data Generation & Gate 3 Performance Evaluation (Verified Real Results)

### 6.1 Streaming `COPY ... FROM STDIN` Synthetic Dataset (3.00 Million Rows)

To produce genuine, repeatable sequential-scan bottlenecks without fabricating delays, Ralph authored a deterministic Python generator (`scripts/data/generate_synthetic_orders.py`) executed on Michell's Primary laptop (`192.168.1.38`) after seeding the 120-product catalog (`scripts/data/seed_catalog.py --catalog 120`) and demo fixture (`schema/fixtures/sample_pickup_seed.sql`).

Key engineering properties of the `--stage 1m` bulk load:

- **High-Throughput Streaming `COPY`:** Streams rows directly into PostgreSQL through reusable `TEMP` staging tables (`ON COMMIT DELETE ROWS`) using `psycopg` `COPY ... FROM STDIN`, committing each 10,000-row batch cleanly (`autocommit=True` per batch commit boundary) to bound transaction memory and WAL spikes.
- **Deterministic Reproducibility (`UUIDv5`):** Uses fixed seeds and deterministic `UUIDv5` identifiers with `ON CONFLICT DO NOTHING RETURNING order_id` joined to `order_items`, ensuring idempotent reruns never duplicate line items.
- **Server-Side Safety Guardrails:** Inspects `inet_server_addr()`, `default_transaction_read_only`, `pg_is_in_recovery()`, and `pg_subscription` before writing, refusing accidental remote writes or writes against logical replicas.
- **Verified Integrity (`0` Violations):** Every synthetic customer and order is flagged `is_synthetic = true` (`AGENTS.md` Rule 8), and all six relational/JSONB/security checks in `schema/scripts/verify_integrity.sql` (`receipt_total_or_missing_lines`, `pickup_before_creation`, `missing_or_negative_stock`, `invalid_selected_options_json`, `hot_drink_with_ice_option`, `non_hashed_or_blank_password`) returned **`0` violations**.

| Table | Verified Row Count (Gate 3–5 Dataset) | Provenance & Distribution Notes |
| --- | ---: | --- |
| `pickup_orders` | **1,000,005** | 1,000,000 deterministic synthetic orders + 5 fixture/demo orders (`'sta-mesa'` 55% weight, `'valenzuela'` & `'quezon-city'` balanced, timestamps anchored through `2026-11-30T23:59:59+08:00`) |
| `order_items` | **1,950,066** | 1–4 lines per order across all 120 products with valid `selected_options` JSONB snapshots matching `products.options_json` |
| `users` | **50,002** | 50,000 synthetic accounts + 2 fixture accounts including `ana.demo@example.com` (`11111111-1111-4111-8111-000000000001`) |
| `products` | **120** | Full offline `kro.` coffee, matcha, non-coffee, frappe, and bakehouse catalog |
| `branch_stock` | **360** | Complete `3 branches × 120 products` lockable inventory matrix |
| `branches` | **3** | `'sta-mesa'`, `'valenzuela'`, `'quezon-city'` |
| **Total Core Rows** | **3,000,556** | **0 integrity violations across all 6 `verify_integrity.sql` checks** |

### 6.2 Gate 3 Indexing Strategy (Alembic Migration `#2`: `20261218_0002`)

Before indexing, `coffee_db` was intentionally held at Alembic revision `20261207_0001` (primary keys and `UNIQUE` constraints only) so JC and Ralph could capture genuine unindexed baselines. Thereafter, Michell applied **Alembic Migration `#2` (`20261218_0002_gate3_indexes.py`)**, which sets `SET LOCAL lock_timeout = '5s'`, creates three targeted B-Tree indexes, validates exact definitions via a `DO $$` catalog check against `pg_get_indexdef(indexrelid)`, `indisvalid`, and `indisready`, and refreshes planner histograms with `ANALYZE pickup_orders, order_items`:

1. **`idx_pickup_orders_branch_created`** — `ON pickup_orders (branch_code, created_at DESC)`
   Eliminates full-table sequential scans and top-N sorts for recent branch pickup queues filtered by `branch_code` and ordered newest-first.
2. **`idx_pickup_orders_user_created_id`** — `ON pickup_orders (user_id, created_at DESC, order_id DESC) WHERE (user_id IS NOT NULL)`
   A **partial composite B-Tree index** that matches `GET /api/v1/me/orders` keyset cursor pagination (`WHERE user_id = $1 AND (created_at, order_id) < ($2, $3) ORDER BY created_at DESC, order_id DESC LIMIT 20`) while excluding anonymous guest orders (`user_id IS NULL`) to reduce index footprint and write overhead.
3. **`idx_order_items_product_slug`** — `ON order_items (product_slug)`
   Supports product-level cross-branch sales analytics on the 1.95M-row `order_items` table (whose primary key leads with `order_id`) and accelerates `ON DELETE RESTRICT` referential integrity verification on `products`.

### 6.3 Verified SQL Benchmark Results (`run_sql_benchmarks.py` & `compare --strict`)

Executed remotely from Windows 2 (JC) against Michell's Primary (`192.168.1.38/32`) over read-only sessions (`default_transaction_read_only=on`, `prepare_threshold=None` to prevent generic-plan switching mid-loop). The automated validator `compare baseline.json indexed.json --strict` confirmed identical row counts, planner parameters, and schema progression (`Alembic 20261207_0001 -> 20261218_0002`) with **`Warnings: 0 (STRICT PASS)`**.

| Scenario | Query Description | Scan Plan (Before -> After) | SQL Exec Time (Before -> After) | SQL Speedup | Client RTT (Before -> After) | RTT Speedup | 8 KB Buffer Pages (Before -> After) | Technical Interpretation |
| --- | --- | --- | --- | ---: | --- | ---: | --- | --- |
| **1a** | User Orders Page 1 (`GET /api/v1/me/orders`) | `Parallel Seq Scan` -> `Index Scan` | `69.874` -> `0.052 ms` | **1,343×** | `83.60` -> `5.68 ms` | **14.71×** | `23,828` -> `28` | Partial composite B-Tree reduces I/O from ~190 MB to ~224 KB (99.88% page reduction). |
| **1b** | User Orders Page 2 (Keyset Cursor) | `Parallel Seq Scan` -> `Index Scan` | `92.417` -> `0.172 ms` | **537×** | `100.29` -> `5.09 ms` | **19.69×** | `23,831` -> `29` | Exercises full `(user_id, created_at DESC, order_id DESC)` composite key without `OFFSET` drift. |
| **2** | Branch 30-Day Recent Orders (`LIMIT 50`) | `Parallel Seq Scan` -> `Index Scan` | `131.723` -> `0.079 ms` | **1,667×** | `136.48` -> `6.48 ms` | **21.07×** | `23,817` -> `55` | Stops immediately after reading 50 newest entries in `idx_pickup_orders_branch_created`. |
| **3** | Branch 30-Day Revenue Aggregation (`SUM`) | `Parallel Seq Scan` -> `Parallel Seq Scan` | `307.352` -> `319.026 ms` | **0.98×** | — | **0.98×** | `61,924` -> `61,956` | **Honest Selectivity Tradeoff:** High selectivity share (~55% `'sta-mesa'` orders) makes Seq Scan + Hash Join cheaper than random heap fetches. |
| **4** | Product Sales Analytics (`order_items`) | `Parallel Seq Scan` -> `Bitmap Index Scan` | `243.898` -> `219.140 ms` | **1.06×** | — | **1.06×** | `61,905` -> `38,139` | `idx_order_items_product_slug` cuts buffer reads by 38.4% via Bitmap Heap Scan; further gains require a covering `INCLUDE` index. |
| **5** | Branch Stock & Category (RO Control) | `Seq Scan` -> `Seq Scan` | `0.099` -> `0.101 ms` | **0.98×** | — | — | `14` -> `14` | **Control Table:** At 360 rows (~14 pages), PostgreSQL rightly favors sequential scan over index traversal. |

### 6.4 Verified End-to-End 150-User Locust HTTP Comparison

To evaluate real customer-facing impact over the full HTTPS + FastAPI + SQLAlchemy + PostgreSQL stack, Ralph ran identical headless Locust tests from the Chromebook (`192.168.1.106`) targeting Menard's Windows 1 HTTPS endpoint (`https://192.168.1.36:8443`) using the exact command parameters `-u 150 -r 15 --tags history --reset-stats -t 60s` before and after Migration `#2` on the exact same 3.00M-row dataset.

| Metric (`GET /api/v1/me/orders (page 1)`) | Before Migration `#2` (`20261207_0001`) | After Migration `#2` (`20261218_0002`) | Observed Improvement |
| --- | ---: | ---: | --- |
| **Median Latency (p50)** | `5,300 ms` | `2,300 ms` | **2.3× faster** (`-3,000 ms`) |
| **95th Percentile Latency (p95)** | `6,000 ms` | `3,200 ms` | **1.88× faster** (`-2,800 ms`) |
| **Maximum Latency (p100)** | `7,481 ms` | `3,600 ms` | **2.08× faster** (cut in half) |
| **Completed Page-1 Requests (60 s)** | `685` | `1,476` | **2.15× higher completion volume** |
| **Total Requests Completed (60 s)** | `1,373` | `2,950` | **2.15× total throughput (`~61.5 req/s`)** |
| **HTTP Error Rate** | `0` (`0.00%`) | `0` (`0.00%`) | **Zero errors under 150 concurrent users** |

**Honest Bottleneck-Shift Analysis:** Why did SQL execution drop by **1,343×** (`69.874 -> 0.052 ms`) while 150-user HTTP median latency improved by **2.3×** (`5,300 -> 2,300 ms`)? Once B-Tree indexing eliminated the PostgreSQL disk/CPU bottleneck down to 52 microseconds, the dominant latency bottleneck shifted cleanly out of the database tier into the **single-process Uvicorn/TLS application worker** handling 150 concurrent HTTPS handshakes, Python JSON serialization, and connection-pool queueing on Windows 1. Identifying this shift empirically — rather than concealing it — demonstrates mature distributed-systems performance diagnostics.

---

## 7. Gate 4 & Gate 5 Distributed Verification (Replication, Load Balancing, Failover & Recovery)

### 7.1 PostgreSQL 18 WAL Logical Replication

On Primary (Windows 3, `192.168.1.38`), Michell configured `wal_level = logical` and bounded `max_slot_wal_keep_size` so a disconnected replica can never exhaust Primary disk storage. An explicit six-table publication was created:

```sql
CREATE PUBLICATION coffee_pub FOR TABLE
    users, branches, products, branch_stock, pickup_orders, order_items;
```

Two tables are deliberately **excluded**: `user_sessions` (ephemeral Primary-only authentication cookies) and `alembic_version` (node-local DDL migration tracking). On MacBook M2 (Diane) and Windows 4 (Rei), empty `coffee_db` databases were migrated independently to revision `20261218_0002`, locked down with replica-mode roles (`setup_roles.sql -v node=replica`, granting strictly `coffee_readonly` and `jc_monitor`), and attached via `CREATE SUBSCRIPTION sub_replica_a` and `CREATE SUBSCRIPTION sub_replica_b`.

- **Verified Steady State:** Both subscribers completed initial table-sync `COPY` across all ~3.00M rows and entered `state = 'streaming'` in `pg_stat_replication` with **`0 B` replay lag**.
- **Documented Logical Replication Limitations:** PostgreSQL logical replication does **not** replicate DDL (`CREATE TABLE`, `CREATE INDEX`, `ALTER TABLE`) or sequence states automatically. Consequently, our architecture uses zero sequences (UUID and composite keys) and runs Alembic migrations identically on Primary and both subscribers prior to replication sync.

### 7.2 HAProxy Layer-4 TCP Read/Write Split & Verification

Diane deployed HAProxy on MacBook M2 (`192.168.1.105`) using `infra/haproxy/haproxy.cfg.template` with three listeners:

- `listen pg_write` (`192.168.1.105:5433`, `mode tcp`): Forwards write and critical-read traffic strictly to `pg_primary` (`192.168.1.38:5432`).
- `listen pg_read` (`192.168.1.105:5434`, `mode tcp`, `balance roundrobin`): Distributes **new TCP connections** across `replica_a` (`192.168.1.105:5432`) and `replica_b` (`192.168.1.104:5432`).
- `listen stats` (`192.168.1.105:8404`, `mode http`): Exposes `/stats;csv`, polled live every 2 seconds by JC's `monitoring/app.py` (`192.168.1.102:8050`).

**Engineering Resolution (`scram-sha-256` Compatibility):** Earlier drafts used `option pgsql-check`, which produces Layer-7 startup `FATAL` errors against PostgreSQL nodes enforcing `scram-sha-256` unless insecure `trust` authentication is opened. Diane replaced this with pure **Layer-4 TCP health checks (`check inter 2s fall 2 rise 2`)**, maintaining strict password authentication on every node while achieving fast ~4-second failure detection.

**Verified 50/50 Read Split & Connection Pooling Honesty:** Running `bash infra/haproxy/verify_read_split.sh --host 192.168.1.105 --port 5434 --count 12` opened 12 fresh unpooled TCP connections as `coffee_readonly` and queried `inet_server_addr()`, confirming an **exact 50/50 alternating round-robin split** (6 connections to `192.168.1.105`, 6 connections to `192.168.1.104`). Note that unlike physical streaming standbys, logical subscribers report `pg_is_in_recovery() = f`, so `inet_server_addr()` and HAProxy `stot`/`scur` counters provide authoritative routing proof. Under persistent SQLAlchemy pooling in FastAPI, HAProxy balances connections at socket-open time rather than per SQL query; therefore, distribution depends on pool concurrency and connection lifetime.

### 7.3 Live Replica B Failover Test (`50/50 -> 100/0 -> 50/50`)

Under active read and monitoring load, Rei executed a live unplanned outage on Windows 4 (`Stop-Service postgresql-x64-18`) while JC's dashboard and HAProxy stats recorded real cluster state transitions:

1. **Pre-Outage Steady State (`50/50`):** `replica_a` and `replica_b` both reported `UP`; read connections balanced evenly across both replicas and replication slots streamed at `0 B` lag.
2. **Failure Detection Window (~4 Seconds):** With `check inter 2s fall 2 rise 2`, HAProxy required two consecutive failed 2-second probes before ejecting `replica_b`. During this honest ~4-second transition window, **6 transient HTTP `503` responses** occurred on in-flight requests bound to already-open pooled TCP sockets targeting the downed node. SQLAlchemy's `pool_pre_ping=True` detected and evicted broken sockets cleanly without crashing FastAPI.
3. **Degraded Continuity (`100/0`):** Immediately after HAProxy marked `replica_b` `DOWN`, 100% of read requests routed cleanly to `replica_a` (`192.168.1.105`) with zero storefront downtime, while writes continued uninterrupted on Michell's Primary. Meanwhile, Primary retained uncommitted replica WAL changes safely inside the `sub_replica_b` replication slot (bounded by `max_slot_wal_keep_size`).
4. **Automatic Recovery (`50/50`):** Upon executing `Start-Service postgresql-x64-18` on Windows 4, Replica B automatically reconnected to `coffee_pub`, replayed all buffered WAL transactions back to **`0 B` lag**, passed two consecutive HAProxy health checks (`rise 2`, ~4 seconds), and resumed balanced `50/50` read serving.

### 7.4 Atomic Backup, Parallel Restore & Hash-Fingerprint Verification

Because logical replication propagates accidental `DELETE` or `DROP` statements to all replicas within milliseconds, **replicas are high-availability read nodes, not backups**. To satisfy Gate 3 and Gate 5 disaster-recovery objectives, Rei engineered `infra/backup/coffee_db_backup_restore.ps1` (`-Jobs 4 -KeepRestore`) paired with `infra/backup/coffee_db_fingerprint.sql`.

- **Backup:** Captures a single repeatable-read logical snapshot using compressed custom archive format (`pg_dump -Fc`), stored strictly outside Git (ignored by `infra/backup/.gitignore` because dumps contain password hashes).
- **Parallel Scratch Restore:** Initializes a clean scratch database from `TEMPLATE template0` and restores in parallel via:
  ```powershell
  pg_restore -j 4 --exit-on-error --no-owner --no-privileges --no-publications --no-subscriptions
  ```
  Omitting publications and subscriptions guarantees that a restored verification database never accidentally joins the live logical replication cluster.
- **Cryptographic Content Verification:** Rather than trusting exit code `0` alone, the harness compares deterministic row counts, Alembic revision, constraints, indexes, and full column-hash fingerprints (`coffee_db_fingerprint.sql`) between source and restored copy, then runs `schema/scripts/verify_integrity.sql`, confirming **`PASS` with `0` integrity violations across all ~3.00M rows**.

---

## 8. Conclusion, Key Tradeoffs & Team Contributions Summary

### 8.1 Summary of Architectural Tradeoffs

| Design Choice | Benefit Achieved | Accepted Tradeoff & Mitigation |
| --- | --- | --- |
| **Option B 7 Tables + `JSONB`** (vs. 10-table 5NF) | Eliminated 4-way option joins on catalog and receipts; simplified logical replication and 3M-row `COPY` loading. | Option validation moves from FK lookup tables to FastAPI Pydantic validators + `jsonb_typeof` checks + `verify_integrity.sql` audits. |
| **Explicit 6-Table Publication** (excluding `user_sessions`) | Keeps ephemeral login cookies local to Primary, avoiding unnecessary WAL churn and protecting session hashes on replicas. | Account auth, checkout, and immediate receipts must target the Primary write pool (`:5433`); only catalog browsing scales onto `:5434`. |
| **Three Targeted B-Tree Indexes** (Migration `#2`) | Delivered 1,343× (`1a`), 537× (`1b`), and 1,667× (`2`) SQL speedups on OLTP lookups with minimal write overhead. | Broad 30-day branch revenue sums (Scenario 3, `0.98×`) remain Seq Scan + Hash Join due to low selectivity; documented honestly rather than over-indexing. |
| **Layer-4 TCP HAProxy Checks** (`check inter 2s fall 2 rise 2`) | Preserves strict `scram-sha-256` authentication on every PostgreSQL node with zero `trust` holes. | Brief ~4-second detection window during abrupt node stop produces minor transient `503`s on dying pooled sockets, mitigated cleanly by `pool_pre_ping=True` and idempotent retries. |
| **Single-Worker HTTPS Uvicorn** (Windows 1) | Simple, deterministic local deployment with predictable in-memory rate limiting and TLS termination. | At 150 concurrent HTTPS users, bottleneck shifts from PostgreSQL (`0.052 ms`) to single-worker TLS/HTTP queueing (`2,300 ms`); scalable via multi-worker ASGI + shared rate-limit store in future work. |

### 8.2 Consolidated Team Contributions & Merged Pull Requests

| Member | Hardware Node | Key Deliverables & Merged PRs |
| --- | --- | --- |
| **Menard** | Windows 1 (`192.168.1.36`) | Gate 1 API contract (`site-docs/api-contract.md`, PR #12); Gate 2 ACID FastAPI backend (`backend/main.py`, `auth.py`, `orders.py`, `database.py`, `test_api.py`, PR #24); Gate 4 dual read/write DB pool routing & LAN HTTPS `:8443` hosting (PR #44). |
| **JC** | Windows 2 (`192.168.1.102`) | Project Lead PR governance; Gate 1 benchmark & monitoring plans (PR #14); Gate 3 read-only SQL runner & `--strict` validator (`benchmarks/run_sql_benchmarks.py`, `workloads.sql`, PR #32, PR #39); Gate 4–5 standalone live monitoring dashboard & `psutil` node agent (`monitoring/*`, PR #40). |
| **Michell** | Windows 3 (`192.168.1.38`) | Option B 7-table ERD, ORM & Migration `#1` `20261207_0001` (`site-docs/erd.md`, `schema/models.py`, `verify_constraints.sql`, `verify_integrity.sql`, PR #11); 4 least-privilege roles (`setup_roles.sql`, `verify_roles.sql`, PR #25); Gate 3 B-Tree index Migration `#2` `20261218_0002` (PR #38); Primary PG 18 hosting, 1M data loading & `coffee_pub` publication. |
| **Rei** | Windows 4 (`192.168.1.104`) | Backup/restore practice & Replica B design (PR #10); Replica B Gate 4 provisioning & verification (`infra/replication/replica-b/*`, PR #42); atomic `coffee_db` backup/restore & row-hash fingerprint suite (`infra/backup/coffee_db_backup_restore.ps1`, `coffee_db_fingerprint.sql`, PR #43, PR #45); live failover execution & cross-PR live PG 18 QA auditing. |
| **Diane** | MacBook M2 (`192.168.1.105`) | Offline LAN & HAProxy architecture plan (PR #13); macOS Replica A setup (`infra/replication/replica-a/*`), HAProxy L4 TCP config template (`infra/haproxy/haproxy.cfg.template`), and unpooled read-split verifier (`verify_read_split.sh`, PR #46); PLDT static LAN configuration & live Replica A + HAProxy hosting. |
| **Ralph** | Chromebook (`192.168.1.106`) | Coffee-shop domain transition (PR #7); 120-product catalog seeder & deterministic `COPY` 1M synthetic order generator (`scripts/data/*`, PR #18, PR #19, PR #23); offline `kro.` storefront (`frontend/*`, PR #20, PR #27, PR #30, PR #34); Locust HTTP load suite (`benchmarks/locust/*`, PR #33, PR #37); Team DBMS Academy & Defense Playbook (`site-docs/learn/*`, PR #16, PR #21, PR #26, PR #29, PR #35, PR #47). |

Through rigorous milestone gating, zero reliance on cloud infrastructure, and full-stack verification from SQL query plans to multi-node failover and hash-verified disaster recovery, the `kro.` DBMS project demonstrates how disciplined relational architecture and empirical instrumentation transform a single-node prototype into a resilient, measurable distributed database system.

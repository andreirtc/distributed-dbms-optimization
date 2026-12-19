# Individual Technical Documentation — Ralph

## Offline `kro.` Storefront, Deterministic `COPY` Synthetic Data Generator, Locust Load Testing & Team DBMS Academy

| Field | Specification |
| --- | --- |
| **Team Member** | Ralph |
| **Assigned Hardware Node** | Chromebook — Linux Crostini (`192.168.1.106`, Subnet `192.168.1.0/24`, Gateway `192.168.1.1`) |
| **Primary Responsibilities** | 120-Product Offline `kro.` Storefront Development & Handoff, Deterministic `COPY` Synthetic Order Generator & Catalog Seeder, Locust HTTP Load-Testing Suite, Team DBMS Academy & Defense Playbook |
| **Merged Pull Requests** | PR #7, #16, #18, #19, #20, #21, #23, #26, #27, #29, #30, #33, #34, #35, #37, #47 (plus Live Defense Scripts tab) |
| **Project Title** | Distributed Coffee Shop & Bakehouse DBMS (`kro.`) |
| **Date** | December 19, 2026 |

---

## Part A — Whole-System Distributed DBMS Mastery

### A.1 Six-Laptop Offline Distributed Architecture

The `kro.` coffee shop and bakehouse DBMS operates strictly offline across six physical laptops connected via a dedicated PLDT FiberHome HG6245D wireless LAN (`192.168.1.0/24`, mask `255.255.255.0`, gateway `192.168.1.1`) with zero cloud databases, zero external CDNs, and zero fabricated metrics. From my Chromebook (`192.168.1.106`), I execute Locust HTTP load tests and live browser storefront sessions against Menard's Windows 1 HTTPS application server (`https://192.168.1.36:8443`), which hosts my compiled offline storefront alongside FastAPI. Menard separates write and critical-read SQLAlchemy pools (`WRITE_DATABASE_URL`, `coffee_app`) from read-only catalog pools (`READ_DATABASE_URL`, `coffee_readonly`), routing through Diane's MacBook M2 HAProxy Layer-4 proxy (`192.168.1.105`: `:5433` Write -> Michell's Primary PostgreSQL 18.7 on Windows 3 at `192.168.1.38:5432`; `:5434` Read -> round-robin balanced across Diane's Replica A on `192.168.1.105:5432` and Rei's Replica B on Windows 4 at `192.168.1.104:5432`). JC (`192.168.1.102`, Windows 2) runs SQL benchmarks and monitors all three PostgreSQL nodes plus HAProxy `:8404/stats;csv` via the standalone operations dashboard (`http://192.168.1.102:8050`).

### A.2 Option B Seven-Table Relational Schema & Controlled Denormalization

Following professor guidance against over-normalizing drink customizations into five unnecessary lookup tables, the team unified around **Option B: seven relational tables** (`users`, `user_sessions`, `branches`, `products`, `branch_stock`, `pickup_orders`, and `order_items`). Six core domain tables stream via WAL logical replication (`coffee_pub`), while `user_sessions` remains strictly **Primary-only**. Three fixed pickup branches (`'sta-mesa'`, `'valenzuela'`, `'quezon-city'`) and 120 menu items produce 360 lockable inventory rows in `branch_stock`. Storing customization definitions in `products.options_json` (`JSONB`) and immutable purchase-time snapshots (`product_name`, `unit_price_cents`, `selected_options`) in `order_items` eliminates four-way joins on catalog and receipt queries while guaranteeing historical accuracy even if menu prices change. All monetary fields store exact integer centavos, domain foreign keys enforce `ON DELETE RESTRICT` (`ON DELETE CASCADE` on `user_sessions` only), and zero PostgreSQL sequences exist.

### A.3 ACID Concurrency Control & End-to-End Security

Checkout transactions on Windows 1 + Windows 3 execute atomically with `SET LOCAL lock_timeout = '2s'`, per-UUID `pg_advisory_xact_lock`, SHA-256 `request_hash` idempotency, server-side price recalculation (`ConfigDict(extra="forbid")`), and deterministic sorted locking (`SELECT ... FROM branch_stock ... ORDER BY product_slug FOR UPDATE`) preventing overselling and deadlocks. Four least-privilege PostgreSQL roles (`coffee_app`, `coffee_readonly`, `jc_monitor`, `replicator`) isolate database duties, while Argon2id password hashing, `HttpOnly` SHA-256 session cookies (`kro_session`), zero-PII 32-byte base64url guest receipt tokens (`X-Guest-Receipt-Token`), and LAN HTTPS plus `STOREFRONT_ORIGIN` protect all user interactions.

### A.4 Gate 3 Scale, Indexing & Verified SQL + HTTP Performance Proof

My streaming `COPY ... FROM STDIN` generator (`--stage 1m`), executed on Michell's roomy Windows 3 laptop (preserving my Chromebook's limited Linux storage per `AGENTS.md` Rule 11), populated **3,000,556 core rows** (`1,000,005` `pickup_orders`, `1,950,066` `order_items`, `50,002` `users`, `120` `products`, `360` `branch_stock`, `3` `branches`, `0` violations on `verify_integrity.sql`). Applying Michell's Migration `#2` (`20261218_0002`: `idx_pickup_orders_branch_created`, partial `idx_pickup_orders_user_created_id`, `idx_order_items_product_slug` + `ANALYZE`) delivered verified gains at both the SQL layer (`compare --strict`, `Warnings: 0 (STRICT PASS)`, Server `192.168.1.38/32`) and my 150-user HTTP Locust layer:

| Layer & Workload | Before (`20261207_0001`) | After (`20261218_0002`) | Observed Impact & Honest Explanation |
| --- | --- | --- | --- |
| **SQL 1a — User Orders Page 1** | `69.874 ms` (`23,828` pages) | `0.052 ms` (`28` pages) | **1,343× SQL** (`14.71×` RTT `83.60 -> 5.68 ms`), partial composite B-Tree `Index Scan`. |
| **SQL 1b — User Orders Page 2** | `92.417 ms` (`23,831` pages) | `0.172 ms` (`29` pages) | **537× SQL** (`19.69×` RTT `100.29 -> 5.09 ms`), composite keyset cursor `Index Scan`. |
| **SQL 2 — Branch 30d Recent** | `131.723 ms` (`23,817` pages) | `0.079 ms` (`55` pages) | **1,667× SQL** (`21.07×` RTT `136.48 -> 6.48 ms`), `idx_pickup_orders_branch_created`. |
| **SQL 3 — Branch 30d Revenue** | `307.352 ms` (`61,924` pages) | `319.026 ms` (`61,956` pages) | `0.98×` — honest selectivity tradeoff where scanning ~55% of rows favors Seq Scan + Hash Join. |
| **SQL 4 — Product Analytics** | `243.898 ms` (`61,905` pages) | `219.140 ms` (`38,139` pages) | `1.06×` via `Bitmap Index Scan`, cutting 8 KB buffer reads by 38.4%. |
| **SQL 5 — Branch Stock Control** | `0.099 ms` (`14` pages) | `0.101 ms` (`14` pages) | `Seq Scan -> Seq Scan` on 360-row control table. |
| **Locust 150-User HTTP (Page 1)** | Median `5,300 ms`, p95 `6,000 ms`, max `7,481 ms`, `685` reqs | Median `2,300 ms`, p95 `3,200 ms`, max `3,600 ms`, `1,476` reqs | **2.3× median speedup**, `1,373 -> 2,950` total (`~61.5 req/s`, `0` errors); remaining 2.3 s queue at 150 concurrent HTTPS users shifted to single Uvicorn/TLS worker. |

### A.5 Gate 4–5 Replication, Load Balancing, Failover & Disaster Recovery

Primary streams the 6 domain tables (`coffee_pub`) to `sub_replica_a` and `sub_replica_b` at `0 B` lag while DDL runs independently via Alembic on every node. Diane's HAProxy splits `:5433` writes and `:5434` reads (`50/50` alternating split verified by `verify_read_split.sh`) using L4 TCP probes (`check inter 2s fall 2 rise 2`) compatible with `scram-sha-256`. Stopping Rei's Replica B proved live failover (`50/50 -> 100/0 -> 50/50`) with 6 honest transient `503`s inside the ~4-second probe window cleanly recovered via `pool_pre_ping=True`, WAL slot buffering on Primary, and automatic zero-loss catch-up on restart. Rei's `coffee_db_backup_restore.ps1` verified `pg_dump -Fc` / `pg_restore -j 4` recovery with full column-hash fingerprinting and `0` violations.

---

## Part B — Individual Role, Ownership, Deliverables & Technical Walkthrough

### B.1 Hardware Node, Network Allocation & Cross-Cutting Delivery Scope

Working on **Chromebook (`192.168.1.106`, Linux Crostini)** with strict storage conservation (`AGENTS.md` Rule 11 — never hosting PostgreSQL bulk copies locally), I developed four integrated pillars handed off cleanly to the team: (1) the **120-product offline `kro.` storefront** (`frontend/`, built and served by Menard on Windows 1); (2) the **catalog seeder and deterministic streaming `COPY` 1M synthetic data generator** (`scripts/data/`, executed by Michell on Windows 3); (3) the **Locust HTTP load-testing suite** (`benchmarks/locust/`, executed live from Chromebook across LAN HTTPS `:8443`); and (4) the **offline Team DBMS Academy & Live Defense Playbook** (`site-docs/learn/visual-lab.html`) enabling all six teammates to master every DBMS layer.

### B.2 Owned Files & Engineering Deliverables

| Path | Merged PRs | Functional Responsibility |
| --- | --- | --- |
| `frontend/build.py`, `frontend/src/*`, `frontend/tests/test_storefront_contract.py` | PR #20, #27, #30, #34 | Self-contained 120-product offline `kro.` storefront bundler compiling zero-CDN `frontend/dist/index.html`, sending zero-based option indices (never prices), generating 32-byte base64url `X-Guest-Receipt-Token` headers, handling `HttpOnly` cookie sessions, and verified by automated Node.js contract tests. |
| `scripts/data/catalog_120.json` & `seed_catalog.py` | PR #19 | Authoritative 120-item coffee shop & bakehouse catalog across 5 categories and 3 locked branches with deterministic `options_json` schemas and centavo pricing. |
| `scripts/data/generate_synthetic_orders.py` & `test_generate_synthetic_orders.py` | PR #18, #23, #37 | Deterministic `UUIDv5` streaming `COPY ... FROM STDIN` generator (`tiny`, `10k`, `100k`, `500k`, `1m`), committing per 10,000-row batch via `ON COMMIT DELETE ROWS` `TEMP` staging tables, enforcing `is_synthetic = true`, refusing writes to replicas/read-only servers, and running `ANALYZE`. |
| `benchmarks/locust/locustfile.py`, `test_locustfile.py`, `README.md` | PR #33, #37 | Contract-accurate Locust load suite modeling guest/account browsing, `--tags history` pagination benchmarks, and transactional checkouts over LAN HTTPS `:8443`, separating expected `409` stock shortages from hard server errors and failing fast on `429` auth throttling. |
| `site-docs/learn/{01..06}-*.md`, `visual-lab.html`, `site-docs/monitoring-blueprint.html` | PR #16, #21, #26, #28, #29, #35, #47 | 100% offline Team DBMS Academy, Visual Reference Atlas, Defense Survival Kit, Live Defense Scripts & Fallback Playbook, and light-mode monitoring UI blueprint handed off to JC. |

### B.3 Operational Commands & Verification Procedures (Chromebook Linux Bash)

```bash
# 1. Verify storefront bundle, zero external URLs, and Option B JS contract tests offline
python3 -B -m unittest discover -s frontend/tests -v

# 2. Verify synthetic data generator & catalog seeder offline (zero PostgreSQL needed on Chromebook)
python3 -B -m unittest discover -s scripts/data -v
python3 scripts/data/generate_synthetic_orders.py --stage tiny --dry-run

# 3. Verify Locust payload/header/cookie contracts offline
python3 -B -m unittest discover -s benchmarks/locust -v

# 4. Run controlled 150-user Gate 3 BEFORE & AFTER HTTP history benchmarks over LAN HTTPS (:8443)
KRO_ENABLE_WRITES=0 KRO_VERIFY_TLS=0 KRO_DEMO_EMAIL="ana.demo@example.com" KRO_DEMO_PASSWORD="<DEMO_PW>" \
  locust -f benchmarks/locust/locustfile.py \
  --host https://192.168.1.36:8443 \
  --headless -u 150 -r 15 --tags history --reset-stats -t 60s \
  --csv /tmp/locust_gate3_u150

# 5. Run Gate 4 mixed read + transactional checkout load over LAN HTTPS (:8443)
KRO_ENABLE_WRITES=1 KRO_VERIFY_TLS=0 \
  locust -f benchmarks/locust/locustfile.py \
  --host https://192.168.1.36:8443 \
  --headless -u 30 -r 5 -t 60s \
  --csv /tmp/locust_gate4_lan
```

### B.4 Specific Engineering Problems Solved & Edge Cases Handled

1. **Streaming `COPY` Batch Commits & Replica Write Protection (PR #23):** Loading 3.00M rows with single-row `INSERT` statements takes tens of minutes and floods WAL, while a single giant transaction risks memory spikes. Using `autocommit=True` per 10,000-row batch with reusable `TEMP` staging tables (`ON COMMIT DELETE ROWS`), `COPY ... FROM STDIN`, and `ON CONFLICT DO NOTHING RETURNING order_id` joined to `order_items` achieves fast idempotent bulk loading. Pre-write checks on `inet_server_addr()`, `pg_is_in_recovery()`, and `pg_subscription` make it impossible to accidentally corrupt a Gate 4 logical replica.
2. **Preserving Unconfirmed Account Checkout Order IDs on Stale Cookie `401` (PR #27):** When a logged-in user's session expired right before clicking checkout, Menard's backend rightly returned HTTP `401`. I updated `frontend/src/app.js` to clear the stale cookie via logout while preserving the pending cart and idempotent `order_id` UUID, verified by a stubbed-fetch behavioral test so the buyer never suffers a duplicate order after signing back in.
3. **Host-Scoped Session Cookie Isolation & Honest Metric Reporting in Locust (PR #33, PR #37):** Mixing guest and logged-in tasks inside one Locust user initially risked leaking `kro_session` cookies across guest checkout requests or hiding rate-limited `429` login failures. I enforced host-scoped cookie handling, guarded guest `--tags history` invocations, separated expected `409` out-of-stock responses from genuine `5xx` errors, and explicitly reported the **`GET /api/v1/me/orders (page 1)`** row rather than polluted `Aggregated` averages.
4. **Resilient Live-Catalog Image Fallbacks & Zero-CDN Offline Compilation (PR #30, PR #34):** `frontend/build.py` bundles all CSS, JavaScript, and local WebP artwork for 120 items with zero external URLs (asserted in CI/unit tests) and adds automatic category image fallbacks if a professor asks the team to `INSERT` a brand-new menu item live during defense.
5. **Explaining the 1,343× SQL vs. 2.3× HTTP Divergence Honestly:** By pairing JC's `0.052 ms` SQL timing with my 150-user `5,300 -> 2,300 ms` Locust trace, I documented clearly why eliminating the PostgreSQL bottleneck exposed single-worker Uvicorn/TLS queueing as the next architectural constraint — turning a potential defense trap into an empirical systems insight.

### B.5 Five Core DBMS Concepts Mastered Through This Role

1. **PostgreSQL `COPY ... FROM STDIN` vs. Row-by-Row `INSERT`:** Understanding why binary/text streaming into staging tables bypasses per-row SQL parse/plan/network round-trip overhead, cutting 3M-row ingestion time by orders of magnitude while respecting foreign-key parent-before-child ordering and `ANALYZE` statistics refresh.
2. **Idempotent Client-to-Database Checkout Design:** Designing storefront flows that generate deterministic client UUIDs, transmit zero-based option indices instead of mutable prices, isolate 32-byte `X-Guest-Receipt-Token` headers from URLs, and retry safely against PostgreSQL `request_hash` verification.
3. **Full-Stack Bottleneck Attribution (Database vs. Application Tier):** Correlating SQL `EXPLAIN (ANALYZE, BUFFERS)` execution latency with multi-user HTTP percentile curves (`p50`, `p95`, `p100`, RPS) to identify when optimization has moved the system's limiting factor out of PostgreSQL and into the ASGI/TLS server tier.
4. **Workload Realism & Synthetic Data Distribution Modeling:** Crafting fixed-seed `UUIDv5` datasets with realistic branch skew (`55%` `'sta-mesa'` producing Scenario 3's honest selectivity tradeoff), variable multi-line basket sizes (`1–4` items), valid `JSONB` option rules (zero hot drinks with ice), and explicit `is_synthetic` provenance labeling.
5. **Cross-System Technical Synthesis & Pedagogical Documentation:** Translating all six layers of our distributed PostgreSQL 18 stack — from B-Tree page I/O and `FOR UPDATE` locking to WAL logical replication, HAProxy Layer-4 routing, and `pg_restore` fingerprinting — into verifiable, offline technical training assets for the entire team.

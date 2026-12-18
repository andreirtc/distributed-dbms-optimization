-- ============================================================================
-- Gate 3 Option B SQL Benchmark Workloads (Aligned with Issue #22 & backend/orders.py)
-- Owner: JC (@johncarloesquillo13-hash) — Windows 2 (JC)
-- Target Schema: Option B Release 1 (`schema/models.py`, Revision 20261207_0001)
--   Tables: users, user_sessions (Primary-only), branches, products,
--           branch_stock, pickup_orders, order_items
--
-- Required Load Order (so Scenario 1a & 1b return real orders for demo user Ana):
--   1. alembic -c schema/alembic.ini upgrade 20261207_0001   (unindexed Act 2 baseline; apply head for Act 3)
--   2. psql -U postgres -d coffee_db -f schema/fixtures/sample_pickup_seed.sql
--   3. python scripts/data/seed_catalog.py --catalog 120
--   4. python scripts/data/generate_synthetic_orders.py --stage 100k   (up to 500k/1m)
--   5. ANALYZE;
--
-- Repeatability: Uses fixed psql variables instead of sliding NOW() windows.
-- Override on the command line when running against a specific dataset, e.g.:
--   psql -v as_of='2026-11-30T23:59:59+08:00' \
--        -v target_branch='sta-mesa' \
--        -v target_user_id='11111111-1111-4111-8111-000000000001' \
--        -v cursor_created_at='2026-11-15T12:00:00+08:00' \
--        -v cursor_order_id='ffffffff-ffff-4fff-bfff-ffffffffffff' \
--        -v target_product='croissant' \
--        -v target_category='coffee' \
--        -f benchmarks/sql/workloads.sql
--
-- Note: Strictly read-only EXPLAIN / SELECT templates (`jc_monitor`).
--       Do NOT run DDL here; coordinate Migration #2 (`0002_*`) with Michell.
-- ============================================================================

\if :{?as_of}
\else
\set as_of '2026-11-30T23:59:59+08:00'
\endif

\if :{?target_branch}
\else
\set target_branch 'sta-mesa'
\endif

\if :{?target_user_id}
\else
\set target_user_id '11111111-1111-4111-8111-000000000001'
\endif

\if :{?cursor_created_at}
\else
\set cursor_created_at '2026-11-15T12:00:00+08:00'
\endif

\if :{?cursor_order_id}
\else
\set cursor_order_id 'ffffffff-ffff-4fff-bfff-ffffffffffff'
\endif

\if :{?target_product}
\else
\set target_product 'croissant'
\endif

\if :{?target_category}
\else
\set target_category 'coffee'
\endif

-- ----------------------------------------------------------------------------
-- Scenario 1a: Customer Order History Page 1 (`GET /api/v1/me/orders`)
-- Matches `backend/orders.py`: WHERE user_id = $1 ORDER BY created_at DESC, order_id DESC
-- Baseline expectation (20261207_0001): Seq Scan / Parallel Seq Scan on
--   pickup_orders + Top-N Sort (user_id is unindexed in Migration 0001)
-- Gate 3 index candidate (Migration #2 — Issue #22):
--   CREATE INDEX idx_pickup_orders_user_created_id
--       ON pickup_orders (user_id, created_at DESC, order_id DESC)
--       WHERE user_id IS NOT NULL;
-- ----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT
    po.order_id,
    po.branch_code,
    b.name AS branch_name,
    po.pickup_at,
    po.total_cents,
    po.is_synthetic,
    po.created_at
FROM pickup_orders AS po
JOIN branches AS b
    ON b.branch_code = po.branch_code
WHERE po.user_id = :'target_user_id'::uuid
ORDER BY po.created_at DESC, po.order_id DESC
LIMIT 20;


-- ----------------------------------------------------------------------------
-- Scenario 1b: Customer Order History Page 2 Keyset Cursor (`GET /api/v1/me/orders?cursor=...`)
-- Matches `backend/orders.py:276-281`: exercises the full 3-column partial index
-- key `(user_id, created_at DESC, order_id DESC) WHERE user_id IS NOT NULL`.
-- ----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT
    po.order_id,
    po.branch_code,
    b.name AS branch_name,
    po.pickup_at,
    po.total_cents,
    po.is_synthetic,
    po.created_at
FROM pickup_orders AS po
JOIN branches AS b
    ON b.branch_code = po.branch_code
WHERE po.user_id = :'target_user_id'::uuid
  AND (po.created_at, po.order_id) < (:'cursor_created_at'::timestamptz, :'cursor_order_id'::uuid)
ORDER BY po.created_at DESC, po.order_id DESC
LIMIT 20;


-- ----------------------------------------------------------------------------
-- Scenario 2: Branch Pickup Queue & 30-Day Recent Orders Lookup (Acts 2 & 3 Hero Query)
-- Matches Issue #22 Acts 2-3 live benchmark query.
-- Baseline expectation (20261207_0001): Parallel Seq Scan on pickup_orders + Sort
-- Gate 3 index candidate (Migration #2 — Issue #22):
--   CREATE INDEX idx_pickup_orders_branch_created
--       ON pickup_orders (branch_code, created_at DESC);
-- ----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT
    po.order_id,
    po.branch_code,
    b.name AS branch_name,
    po.user_id,
    po.pickup_at,
    po.total_cents,
    po.is_synthetic,
    po.created_at
FROM pickup_orders AS po
JOIN branches AS b
    ON b.branch_code = po.branch_code
WHERE po.branch_code = :'target_branch'
  AND po.created_at >= (:'as_of'::timestamptz - INTERVAL '30 days')
  AND po.created_at <= :'as_of'::timestamptz
ORDER BY po.created_at DESC
LIMIT 50;


-- ----------------------------------------------------------------------------
-- Scenario 3: Fixed-Window Branch Sales & Revenue Aggregation (Selectivity Tradeoff)
-- Honest DBMS benchmark case: because a 30-day slice of 'sta-mesa' (55% branch
-- weight) touches a large share of pickup_orders & order_items, PostgreSQL's
-- cost-based planner may still choose Parallel Seq Scan + Hash Join over an
-- index scan. Present honestly as an example of selectivity limits!
-- ----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT
    p.category,
    p.product_slug,
    p.name AS product_name,
    SUM(oi.quantity) AS units_sold,
    SUM(oi.quantity::bigint * oi.unit_price_cents::bigint) AS revenue_cents
FROM pickup_orders AS po
JOIN order_items AS oi
    ON oi.order_id = po.order_id
JOIN products AS p
    ON p.product_slug = oi.product_slug
WHERE po.branch_code = :'target_branch'
  AND po.created_at >= (:'as_of'::timestamptz - INTERVAL '30 days')
  AND po.created_at <= :'as_of'::timestamptz
GROUP BY p.category, p.product_slug, p.name
ORDER BY revenue_cents DESC, units_sold DESC;


-- ----------------------------------------------------------------------------
-- Scenario 4: Product-Level Sales Analytics Across Branches (`order_items`)
-- Baseline expectation (20261207_0001): Seq Scan / Parallel Seq Scan on
--   order_items (PK is (order_id, line_number), so product_slug is unindexed)
-- Gate 3 index candidate (Migration #2 — Issue #22):
--   CREATE INDEX idx_order_items_product_slug
--       ON order_items (product_slug);
--   (Also justifies the order_items -> products ON DELETE RESTRICT FK check;
--    if heap fetches remain heavy on 1M+ rows, evaluate a covering index:
--    (product_slug, order_id) INCLUDE (quantity, unit_price_cents).)
-- ----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT
    po.branch_code,
    COUNT(DISTINCT oi.order_id) AS order_count,
    SUM(oi.quantity) AS units_sold,
    SUM(oi.quantity::bigint * oi.unit_price_cents::bigint) AS revenue_cents
FROM order_items AS oi
JOIN pickup_orders AS po
    ON po.order_id = oi.order_id
WHERE oi.product_slug = :'target_product'
  AND po.created_at >= (:'as_of'::timestamptz - INTERVAL '30 days')
  AND po.created_at <= :'as_of'::timestamptz
GROUP BY po.branch_code
ORDER BY revenue_cents DESC, po.branch_code ASC;


-- ----------------------------------------------------------------------------
-- Scenario 5: Branch Stock Availability & Category Filter (Read-Replica Path)
-- Distinct from GET /api/v1/catalog (which returns the full catalog without
-- branch stock). Reads Option B products.category + products.options_json
-- directly (zero joins to dropped category/option lookup tables).
-- Measures: Small-table join efficiency, shared buffer hit ratio, and Gate 4
-- read-replica connection distribution through HAProxy.
-- ----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT
    p.category,
    p.product_slug,
    p.name AS product_name,
    p.price_cents,
    bs.quantity AS branch_stock_qty,
    p.options_json
FROM products AS p
JOIN branch_stock AS bs
    ON bs.product_slug = p.product_slug
   AND bs.branch_code = :'target_branch'
WHERE p.category = :'target_category'
  AND bs.quantity > 0
ORDER BY p.position ASC;

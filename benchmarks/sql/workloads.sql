-- ============================================================================
-- Gate 3 Option B SQL Benchmark Workloads (Aligned with Issue #22 & backend/orders.py)
-- Owner: JC (@johncarloesquillo13-hash) — Windows 2 (JC)
-- Target Schema: Option B Release 1 (`schema/models.py`, Revision 20261207_0001)
--   Tables: users, user_sessions (Primary-only), branches, products,
--           branch_stock, pickup_orders, order_items
--
-- Repeatability: Uses fixed psql variables instead of sliding NOW() windows.
-- Override on the command line when running against a specific dataset, e.g.:
--   psql -v as_of='2026-11-30T23:59:59+08:00' \
--        -v target_branch='sta-mesa' \
--        -v target_user_id='11111111-1111-4111-8111-000000000001' \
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

\if :{?target_product}
\else
\set target_product 'croissant'
\endif

\if :{?target_category}
\else
\set target_category 'coffee'
\endif

-- ----------------------------------------------------------------------------
-- Scenario 1: Customer Order History (`GET /api/v1/me/orders` keyset query)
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
-- Scenario 3: Fixed-Window Branch Sales & Revenue Aggregation
-- Baseline expectation (20261207_0001): Parallel Seq Scan on pickup_orders &
--   order_items + Hash Join / Hash Aggregate
-- Gate 3 optimization (Migration #2 — Issue #22):
--   idx_pickup_orders_branch_created narrows the branch + date slice first;
--   order_items PK (order_id, line_number) supports order_id joins.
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

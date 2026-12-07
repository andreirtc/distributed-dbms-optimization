-- ============================================================================
-- Gate 1 Option B SQL Benchmark Workloads (for Gate 3 Execution)
-- Owner: JC (@johncarloesquillo13-hash) — Windows 2 (JC)
-- Target Schema: PR #11 Option B Release 1 (schema/models.py, Revision 20261207_0001)
--   Tables: users, user_sessions (Primary-only), branches, products,
--           branch_stock, pickup_orders, order_items
--
-- Repeatability: Uses fixed psql variables instead of sliding NOW() windows.
-- Override on the command line when running against a specific dataset, e.g.:
--   psql -v as_of='2026-11-30T23:59:59+08:00' \
--        -v target_branch='sta-mesa' \
--        -v target_user_id='11111111-1111-4111-8111-000000000001' \
--        -v target_category='coffee' \
--        -f benchmarks/sql/workloads.sql
--
-- Note: Read-only SELECT / EXPLAIN templates. Do NOT run DDL here; coordinate
--       any Gate 3 index migration (0002_*) with Michell (Windows 3).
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

\if :{?target_category}
\else
\set target_category 'coffee'
\endif

-- ----------------------------------------------------------------------------
-- Scenario 1: Customer Order History (Release 1 — GET /api/v1/me/orders)
-- Baseline expectation (20261207_0001): Seq Scan / Parallel Seq Scan on
--   pickup_orders + Top-N Sort (user_id is unindexed in Migration 0001)
-- Gate 3 index candidate (0002_*):
--   CREATE INDEX idx_pickup_orders_user_created
--       ON pickup_orders (user_id, created_at DESC);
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
ORDER BY po.created_at DESC
LIMIT 20;


-- ----------------------------------------------------------------------------
-- Scenario 2: Branch Pickup Queue & Recent Orders Lookup
-- Baseline expectation (20261207_0001): Seq Scan / Parallel Seq Scan on
--   pickup_orders + Sort / Gather Merge
-- Gate 3 index candidate (0002_*):
--   CREATE INDEX idx_pickup_orders_branch_created
--       ON pickup_orders (branch_code, created_at);
--   (B-trees support backward scans cleanly for ORDER BY created_at DESC.)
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
LIMIT 25;


-- ----------------------------------------------------------------------------
-- Scenario 3: Fixed-Window Product Sales & Revenue Aggregation
-- Baseline expectation (20261207_0001): Seq Scan / Parallel Seq Scan on
--   pickup_orders & order_items + Hash Join / Hash Aggregate
-- Gate 3 index candidate (0002_*):
--   pickup_orders (branch_code, created_at) narrows the branch + date slice;
--   order_items PK (order_id, line_number) already supports order_id joins
--   (no redundant order_items secondary index needed).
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
-- Scenario 4: Branch Stock Availability & Category Filter (Read-Replica Path)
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

-- ============================================================================
-- Gate 1 Draft SQL Benchmark Workloads (for Gate 3 Execution)
-- Owner: JC (@jcfe13) — Windows 2 (JC)
-- Target Schema: PR #11 Tier 1 Core Pickup (schema/models.py, Migration 0001)
-- Note: Read-only SELECT / EXPLAIN templates. Do NOT run DDL here; coordinate
--       any Gate 3 index migration (0003_*) with Michell (Windows 3).
-- ============================================================================

-- ----------------------------------------------------------------------------
-- Scenario 1: Branch Pickup Queue & Recent Orders Lookup
-- Baseline expectation (0001): Seq Scan on pickup_orders + Sort (Top-N)
-- Gate 3 index candidate: (branch_code, created_at DESC)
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
    ON b.code = po.branch_code
WHERE po.branch_code = 'sta-mesa'
  AND po.created_at >= NOW() - INTERVAL '30 days'
ORDER BY po.created_at DESC
LIMIT 25;


-- ----------------------------------------------------------------------------
-- Scenario 2: Time-Windowed Product Sales & Revenue Aggregation
-- Baseline expectation (0001): Seq Scan on pickup_orders & order_items + Hash Join
-- Gate 3 index candidates:
--   - pickup_orders (branch_code, created_at DESC)
--   - order_items (order_id, product_slug) INCLUDE (quantity, unit_price_cents)
-- ----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT
    c.name AS category_name,
    p.slug AS product_slug,
    p.name AS product_name,
    SUM(oi.quantity) AS units_sold,
    SUM(oi.quantity::bigint * oi.unit_price_cents::bigint) AS revenue_cents
FROM pickup_orders AS po
JOIN order_items AS oi
    ON oi.order_id = po.order_id
JOIN products AS p
    ON p.slug = oi.product_slug
JOIN categories AS c
    ON c.id = p.category
WHERE po.branch_code = 'sta-mesa'
  AND po.created_at >= NOW() - INTERVAL '30 days'
GROUP BY c.name, p.slug, p.name
ORDER BY revenue_cents DESC, units_sold DESC;


-- ----------------------------------------------------------------------------
-- Scenario 3: Branch Catalog Availability & Option Choices (Read-Replica Path)
-- Measures: Multi-table join cost, buffer hits, and Gate 4 read-replica offload
-- ----------------------------------------------------------------------------
EXPLAIN (ANALYZE, BUFFERS)
SELECT
    c.id AS category_id,
    c.name AS category_name,
    p.slug AS product_slug,
    p.name AS product_name,
    p.price_cents,
    bs.quantity AS branch_stock_qty,
    og.code AS group_code,
    og.label AS group_label,
    og.multiple,
    oc.choice_number,
    oc.label AS choice_label,
    oc.surcharge_cents
FROM products AS p
JOIN categories AS c
    ON c.id = p.category
JOIN branch_stock AS bs
    ON bs.product_slug = p.slug
   AND bs.branch_code = 'sta-mesa'
LEFT JOIN product_option_groups AS pog
    ON pog.product_slug = p.slug
LEFT JOIN option_groups AS og
    ON og.code = pog.group_code
LEFT JOIN option_choices AS oc
    ON oc.group_code = og.code
WHERE bs.quantity > 0
ORDER BY p.position ASC, pog.position ASC, oc.choice_number ASC;


-- ----------------------------------------------------------------------------
-- Deferred Scenario 4 (Tier 2 — Only if customer accounts are approved later)
-- Placeholder only; pickup_orders.customer_id does not exist in Migration 0001.
-- ----------------------------------------------------------------------------
-- EXPLAIN (ANALYZE, BUFFERS)
-- SELECT order_id, branch_code, pickup_at, total_cents, created_at
-- FROM pickup_orders
-- WHERE customer_id = '00000000-0000-0000-0000-000000000000'::uuid
-- ORDER BY created_at DESC
-- LIMIT 20;

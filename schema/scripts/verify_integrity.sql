-- Read-only relational, JSONB & security integrity audit for Option B (Gate 1–3).
-- Expected result: EVERY check_name reports violations = 0. Modifies zero rows.

WITH totals AS (
    SELECT
        order_id,
        count(*) AS lines,
        sum(quantity::bigint * unit_price_cents) AS cents
    FROM order_items
    GROUP BY order_id
),
violations AS (
    SELECT 'receipt_total_or_missing_lines' AS check_name, count(*) AS violations
    FROM pickup_orders AS orders
    LEFT JOIN totals USING (order_id)
    WHERE totals.lines IS NULL OR orders.total_cents <> totals.cents

    UNION ALL
    SELECT 'pickup_before_creation', count(*)
    FROM pickup_orders
    WHERE pickup_at < created_at

    UNION ALL
    SELECT 'missing_or_negative_stock', count(*)
    FROM branches
    CROSS JOIN products
    LEFT JOIN branch_stock AS stock
      ON stock.branch_code = branches.branch_code
     AND stock.product_slug = products.product_slug
    WHERE stock.quantity IS NULL OR stock.quantity < 0

    UNION ALL
    SELECT 'invalid_selected_options_json', count(*)
    FROM order_items AS item
    JOIN products AS prod ON prod.product_slug = item.product_slug
    WHERE jsonb_typeof(item.selected_options) <> 'object'
       OR EXISTS (
           SELECT 1
           FROM jsonb_object_keys(item.selected_options) AS chosen_key
           WHERE NOT (prod.options_json ? chosen_key)
       )

    UNION ALL
    SELECT 'hot_drink_with_ice_option', count(*)
    FROM order_items
    WHERE selected_options ->> 'temperature' = 'Hot'
      AND selected_options ? 'ice'

    UNION ALL
    SELECT 'non_hashed_or_blank_password', count(*)
    FROM users
    WHERE password_hash !~ '^\$(argon2|2[aby]\$)'
)
SELECT check_name, violations
FROM violations
ORDER BY check_name;

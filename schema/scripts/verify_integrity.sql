-- Read-only relational & business-rule integrity audit (Gate 1–3).
-- Aligned with Ralph's experiments/kro-local/verify_pickup_integrity.sql plus hot-drink ice audit.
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
    SELECT 'option_not_allowed_for_product', count(*)
    FROM order_item_options AS selected
    JOIN order_items AS item USING (order_id, line_number)
    LEFT JOIN product_option_groups AS allowed
      ON allowed.product_slug = item.product_slug
     AND allowed.group_code = selected.group_code
    WHERE allowed.group_code IS NULL

    UNION ALL
    SELECT 'multiple_choices_in_single_select_group', count(*)
    FROM (
        SELECT selected.order_id, selected.line_number, selected.group_code
        FROM order_item_options AS selected
        JOIN option_groups AS groups ON groups.code = selected.group_code
        WHERE NOT groups.multiple
        GROUP BY selected.order_id, selected.line_number, selected.group_code
        HAVING count(*) > 1
    ) AS repeated

    UNION ALL
    SELECT 'missing_or_negative_stock', count(*)
    FROM branches
    CROSS JOIN products
    LEFT JOIN branch_stock AS stock
      ON stock.branch_code = branches.code
     AND stock.product_slug = products.slug
    WHERE stock.quantity IS NULL OR stock.quantity < 0

    UNION ALL
    SELECT 'hot_drink_with_ice_option', count(*)
    FROM order_item_options AS temp_sel
    JOIN order_item_options AS ice_sel
      ON ice_sel.order_id = temp_sel.order_id
     AND ice_sel.line_number = temp_sel.line_number
    WHERE temp_sel.group_code = 'temperature'
      AND temp_sel.choice_number = 1
      AND ice_sel.group_code = 'ice'
)
SELECT check_name, violations
FROM violations
ORDER BY check_name;

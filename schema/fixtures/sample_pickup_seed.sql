-- Tiny deterministic synthetic Gate 1 fixture (Issue #3 — Michell, aligned with Ralph's PR #8 catalog.json).
-- Safe to run against a freshly migrated local `coffee_db` (idempotent via ON CONFLICT DO NOTHING).
-- All records here are clearly labeled synthetic test data, NOT real customer transactions.

BEGIN;

-- 1. Categories (0..4 matching experiments/kro-local/catalog.json)
INSERT INTO categories (id, name, position) VALUES
    (0, 'Coffee', 0),
    (1, 'Matcha Series', 1),
    (2, 'Non-Coffee', 2),
    (3, 'Frappés', 3),
    (4, 'Bakehouse', 4)
ON CONFLICT (id) DO NOTHING;

-- 2. Option groups (all 8 groups from catalog.json)
INSERT INTO option_groups (code, label, multiple) VALUES
    ('temperature', 'Temperature', false),
    ('size',        'Cup size', false),
    ('milk',        'Milk choice', false),
    ('shots',       'Espresso shots', false),
    ('ice',         'Ice level', false),
    ('sweetness',   'Sweetness', false),
    ('toppings',    'Toppings & add-ons', true),
    ('serving',     'Serving preference', false)
ON CONFLICT (code) DO NOTHING;

-- 3. Option choices (all 22 choices; surcharges in exact integer centavos)
INSERT INTO option_choices (group_code, choice_number, label, surcharge_cents) VALUES
    ('temperature', 0, 'Iced', 0),
    ('temperature', 1, 'Hot', 0),
    ('size',        0, 'Regular 12 oz', 0),
    ('size',        1, 'Upsize 16 oz', 2500),
    ('milk',        0, 'Whole milk', 0),
    ('milk',        1, 'Oat milk', 2500),
    ('milk',        2, 'Soy milk', 2000),
    ('milk',        3, 'Almond milk', 2500),
    ('shots',       0, 'Standard', 0),
    ('shots',       1, 'Extra shot', 3500),
    ('shots',       2, 'Decaf', 0),
    ('ice',         0, 'Less ice', 0),
    ('ice',         1, 'Regular ice', 0),
    ('ice',         2, 'Extra ice', 0),
    ('sweetness',   0, '50%', 0),
    ('sweetness',   1, '100%', 0),
    ('sweetness',   2, '120%', 0),
    ('toppings',    0, 'Extra sea-salt cream', 3000),
    ('toppings',    1, 'Caramel drizzle', 2000),
    ('toppings',    2, 'Cookie crumble', 2500),
    ('serving',     0, 'As served', 0),
    ('serving',     1, 'Warmed', 0)
ON CONFLICT (group_code, choice_number) DO NOTHING;

-- 4. Representative sample products (7 items spanning all 5 categories, incl. zero-option tiramisu)
INSERT INTO products (slug, category, position, name, price_cents, presentation) VALUES
    ('spanish',    0, 0, 'Spanish Condensed Latte',   11500, '{"fixture": "gate1_sample", "synthetic": true}'::jsonb),
    ('seasalt',    0, 1, 'Seasalt Brown Sugar Latte', 14500, '{"fixture": "gate1_sample", "synthetic": true}'::jsonb),
    ('matcha',     1, 2, 'Classic Matcha Latte',      15500, '{"fixture": "gate1_sample", "synthetic": true}'::jsonb),
    ('chocolate',  2, 3, 'Iced Dark Chocolate',       13000, '{"fixture": "gate1_sample", "synthetic": true}'::jsonb),
    ('ube-frappe', 3, 4, 'Ube Cream Frappé',          15500, '{"fixture": "gate1_sample", "synthetic": true}'::jsonb),
    ('croissant',  4, 5, 'Butter Croissant',           9500, '{"fixture": "gate1_sample", "synthetic": true}'::jsonb),
    ('tiramisu',   4, 6, 'Classic Espresso Tiramisu', 17500, '{"fixture": "gate1_sample", "synthetic": true}'::jsonb)
ON CONFLICT (slug) DO NOTHING;

-- 5. Allowed option groups per product (matching catalog.json; tiramisu intentionally has 0 groups)
INSERT INTO product_option_groups (product_slug, group_code, position) VALUES
    ('spanish', 'temperature', 0),
    ('spanish', 'size',        1),
    ('spanish', 'milk',        2),
    ('spanish', 'shots',       3),
    ('spanish', 'ice',         4),
    ('spanish', 'sweetness',   5),

    ('seasalt', 'temperature', 0),
    ('seasalt', 'size',        1),
    ('seasalt', 'milk',        2),
    ('seasalt', 'shots',       3),
    ('seasalt', 'ice',         4),
    ('seasalt', 'sweetness',   5),
    ('seasalt', 'toppings',    6),

    ('matcha', 'temperature', 0),
    ('matcha', 'size',        1),
    ('matcha', 'milk',        2),
    ('matcha', 'ice',         3),
    ('matcha', 'sweetness',   4),
    ('matcha', 'toppings',    5),

    ('chocolate', 'temperature', 0),
    ('chocolate', 'size',        1),
    ('chocolate', 'milk',        2),
    ('chocolate', 'ice',         3),
    ('chocolate', 'sweetness',   4),
    ('chocolate', 'toppings',    5),

    ('ube-frappe', 'size',      0),
    ('ube-frappe', 'milk',      1),
    ('ube-frappe', 'sweetness', 2),
    ('ube-frappe', 'toppings',  3),

    ('croissant', 'serving', 0)
ON CONFLICT (product_slug, group_code) DO NOTHING;

-- 6. Branches (matching experiments/kro-local/db.py)
INSERT INTO branches (code, name, position) VALUES
    ('sta-mesa',    'Sta. Mesa',    0),
    ('valenzuela',  'Valenzuela',   1),
    ('quezon-city', 'Quezon City',  2)
ON CONFLICT (code) DO NOTHING;

-- 7. Branch stock (21 rows: starting at 30 units, net of the 3 deterministic sample orders below)
INSERT INTO branch_stock (branch_code, product_slug, quantity)
SELECT
    b.code,
    p.slug,
    CASE
        WHEN b.code = 'sta-mesa'    AND p.slug = 'spanish'    THEN 29
        WHEN b.code = 'sta-mesa'    AND p.slug = 'croissant'  THEN 28
        WHEN b.code = 'valenzuela'  AND p.slug = 'matcha'     THEN 29
        WHEN b.code = 'quezon-city' AND p.slug = 'tiramisu'   THEN 29
        WHEN b.code = 'quezon-city' AND p.slug = 'ube-frappe' THEN 29
        ELSE 30
    END
FROM branches AS b
CROSS JOIN products AS p
ON CONFLICT (branch_code, product_slug) DO NOTHING;

-- 8. Three deterministic synthetic pickup orders (is_synthetic = true)
INSERT INTO pickup_orders (order_id, request_hash, branch_code, pickup_at, total_cents, is_synthetic, created_at) VALUES
    (
        '11111111-2026-4112-8001-000000000001'::uuid,
        encode(sha256('gate1-sample-seed-20261128-order-1'::bytea), 'hex'),
        'sta-mesa',
        '2026-11-28T08:30:00+08:00'::timestamptz,
        39000,
        true,
        '2026-11-28T08:00:00+08:00'::timestamptz
    ),
    (
        '11111111-2026-4112-8001-000000000002'::uuid,
        encode(sha256('gate1-sample-seed-20261128-order-2'::bytea), 'hex'),
        'valenzuela',
        '2026-11-28T09:15:00+08:00'::timestamptz,
        20000,
        true,
        '2026-11-28T09:15:00+08:00'::timestamptz
    ),
    (
        '11111111-2026-4112-8001-000000000003'::uuid,
        encode(sha256('gate1-sample-seed-20261128-order-3'::bytea), 'hex'),
        'quezon-city',
        '2026-11-28T15:00:00+08:00'::timestamptz,
        35000,
        true,
        '2026-11-28T14:00:00+08:00'::timestamptz
    )
ON CONFLICT (order_id) DO NOTHING;

-- 9. Order line items (preserving purchase-time product_name & unit_price_cents)
INSERT INTO order_items (order_id, line_number, product_slug, product_name, quantity, unit_price_cents) VALUES
    -- Order 1 (Sta. Mesa): 1x Iced Spanish (11500 + 2500 + 2500 + 3500 = 20000) + 2x Butter Croissant (9500 * 2 = 19000) = 39000
    ('11111111-2026-4112-8001-000000000001'::uuid, 0, 'spanish',    'Spanish Condensed Latte',   1, 20000),
    ('11111111-2026-4112-8001-000000000001'::uuid, 1, 'croissant',  'Butter Croissant',          2,  9500),
    -- Order 2 (Valenzuela): 1x Hot Matcha (no ice; 15500 + 2000 + 2500 = 20000)
    ('11111111-2026-4112-8001-000000000002'::uuid, 0, 'matcha',     'Classic Matcha Latte',      1, 20000),
    -- Order 3 (Quezon City): 1x Tiramisu (0 options = 17500) + 1x Ube Frappe (15500 + 2000 = 17500) = 35000
    ('11111111-2026-4112-8001-000000000003'::uuid, 0, 'tiramisu',   'Classic Espresso Tiramisu', 1, 17500),
    ('11111111-2026-4112-8001-000000000003'::uuid, 1, 'ube-frappe', 'Ube Cream Frappé',          1, 17500)
ON CONFLICT (order_id, line_number) DO NOTHING;

-- 10. Selected option snapshots
INSERT INTO order_item_options (order_id, line_number, group_code, choice_number, choice_label, surcharge_cents) VALUES
    -- Order 1, Line 0: Iced Spanish Condensed Latte
    ('11111111-2026-4112-8001-000000000001'::uuid, 0, 'temperature', 0, 'Iced',            0),
    ('11111111-2026-4112-8001-000000000001'::uuid, 0, 'size',        1, 'Upsize 16 oz', 2500),
    ('11111111-2026-4112-8001-000000000001'::uuid, 0, 'milk',        1, 'Oat milk',     2500),
    ('11111111-2026-4112-8001-000000000001'::uuid, 0, 'shots',       1, 'Extra shot',   3500),
    ('11111111-2026-4112-8001-000000000001'::uuid, 0, 'ice',         1, 'Regular ice',     0),
    ('11111111-2026-4112-8001-000000000001'::uuid, 0, 'sweetness',   1, '100%',            0),
    -- Order 1, Line 1: Butter Croissant
    ('11111111-2026-4112-8001-000000000001'::uuid, 1, 'serving',     1, 'Warmed',          0),
    -- Order 2, Line 0: Hot Classic Matcha Latte (multi-select toppings; intentionally omits ice)
    ('11111111-2026-4112-8001-000000000002'::uuid, 0, 'temperature', 1, 'Hot',             0),
    ('11111111-2026-4112-8001-000000000002'::uuid, 0, 'size',        0, 'Regular 12 oz',   0),
    ('11111111-2026-4112-8001-000000000002'::uuid, 0, 'milk',        0, 'Whole milk',      0),
    ('11111111-2026-4112-8001-000000000002'::uuid, 0, 'sweetness',   0, '50%',             0),
    ('11111111-2026-4112-8001-000000000002'::uuid, 0, 'toppings',    1, 'Caramel drizzle', 2000),
    ('11111111-2026-4112-8001-000000000002'::uuid, 0, 'toppings',    2, 'Cookie crumble',  2500),
    -- Order 3, Line 0: Classic Espresso Tiramisu (0 options)
    -- Order 3, Line 1: Ube Cream Frappe
    ('11111111-2026-4112-8001-000000000003'::uuid, 1, 'size',        0, 'Regular 12 oz',   0),
    ('11111111-2026-4112-8001-000000000003'::uuid, 1, 'milk',        2, 'Soy milk',     2000),
    ('11111111-2026-4112-8001-000000000003'::uuid, 1, 'sweetness',   1, '100%',            0)
ON CONFLICT (order_id, line_number, group_code, choice_number) DO NOTHING;

COMMIT;

-- Summary row counts after seeding
SELECT 'categories'            AS table_name, count(*) AS row_count FROM categories
UNION ALL SELECT 'option_groups',         count(*) FROM option_groups
UNION ALL SELECT 'option_choices',        count(*) FROM option_choices
UNION ALL SELECT 'products',              count(*) FROM products
UNION ALL SELECT 'product_option_groups', count(*) FROM product_option_groups
UNION ALL SELECT 'branches',              count(*) FROM branches
UNION ALL SELECT 'branch_stock',          count(*) FROM branch_stock
UNION ALL SELECT 'pickup_orders',         count(*) FROM pickup_orders
UNION ALL SELECT 'order_items',           count(*) FROM order_items
UNION ALL SELECT 'order_item_options',    count(*) FROM order_item_options
ORDER BY table_name;

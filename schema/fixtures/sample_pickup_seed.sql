-- Tiny deterministic synthetic Gate 1 fixture for Option B (Issue #3 / Issue #15).
-- Safe to run repeatedly against a freshly migrated local PostgreSQL 18 DB (ON CONFLICT DO NOTHING).
-- All records here are clearly labeled synthetic test data, NOT real customer accounts or orders.

BEGIN;

-- 1. Synthetic demo users (Argon2id-formatted placeholder hashes; never real or plaintext passwords)
INSERT INTO users (user_id, email, password_hash, full_name, is_synthetic, created_at) VALUES
    (
        '11111111-1111-4111-8111-000000000001'::uuid,
        'ana.demo@example.com',
        '$argon2id$v=19$m=65536,t=3,p=4$SYNTHETICDEMOANA000001$PlaceholderHashNotForProductionLogin00000001',
        'Ana Santos (Synthetic Demo)',
        true,
        '2026-11-20T09:00:00+08:00'::timestamptz
    ),
    (
        '11111111-1111-4111-8111-000000000002'::uuid,
        'ben.demo@example.com',
        '$argon2id$v=19$m=65536,t=3,p=4$SYNTHETICDEMOBEN000002$PlaceholderHashNotForProductionLogin00000002',
        'Ben Reyes (Synthetic Demo)',
        true,
        '2026-11-21T10:30:00+08:00'::timestamptz
    )
ON CONFLICT (user_id) DO NOTHING;

-- 2. One sample Primary-only session row for Ana
INSERT INTO user_sessions (session_id, user_id, token_hash, expires_at, created_at) VALUES
    (
        '22222222-2222-4222-8222-000000000001'::uuid,
        '11111111-1111-4111-8111-000000000001'::uuid,
        encode(sha256('gate1-option-b-sample-session-ana'::bytea), 'hex'),
        '2026-12-05T07:45:00+08:00'::timestamptz,
        '2026-11-28T07:45:00+08:00'::timestamptz
    )
ON CONFLICT (session_id) DO NOTHING;

-- 3. Pickup branches (matching experiments/kro-local/db.py)
INSERT INTO branches (branch_code, name, position) VALUES
    ('sta-mesa',    'Sta. Mesa',   0),
    ('valenzuela',  'Valenzuela',  1),
    ('quezon-city', 'Quezon City', 2)
ON CONFLICT (branch_code) DO NOTHING;

-- 4. Representative sample products (7 items spanning all 5 categories with Option B options_json)
INSERT INTO products (product_slug, category, position, name, price_cents, options_json, presentation) VALUES
    (
        'spanish', 'coffee', 0, 'Spanish Condensed Latte', 11500,
        '{
            "temperature": {"label": "Temperature", "multi": false, "values": [["Iced", 0], ["Hot", 0]]},
            "size":        {"label": "Cup size", "multi": false, "values": [["Regular 12 oz", 0], ["Upsize 16 oz", 2500]]},
            "milk":        {"label": "Milk choice", "multi": false, "values": [["Whole milk", 0], ["Oat milk", 2500], ["Soy milk", 2000], ["Almond milk", 2500]]},
            "shots":       {"label": "Espresso shots", "multi": false, "values": [["Standard", 0], ["Extra shot", 3500], ["Decaf", 0]]},
            "ice":         {"label": "Ice level", "multi": false, "values": [["Less ice", 0], ["Regular ice", 0], ["Extra ice", 0]]},
            "sweetness":   {"label": "Sweetness", "multi": false, "values": [["50%", 0], ["100%", 0], ["120%", 0]]}
        }'::jsonb,
        '{"fixture": "gate1_option_b_sample", "synthetic": true}'::jsonb
    ),
    (
        'seasalt', 'coffee', 1, 'Seasalt Brown Sugar Latte', 14500,
        '{
            "temperature": {"label": "Temperature", "multi": false, "values": [["Iced", 0], ["Hot", 0]]},
            "size":        {"label": "Cup size", "multi": false, "values": [["Regular 12 oz", 0], ["Upsize 16 oz", 2500]]},
            "milk":        {"label": "Milk choice", "multi": false, "values": [["Whole milk", 0], ["Oat milk", 2500], ["Soy milk", 2000], ["Almond milk", 2500]]},
            "shots":       {"label": "Espresso shots", "multi": false, "values": [["Standard", 0], ["Extra shot", 3500], ["Decaf", 0]]},
            "ice":         {"label": "Ice level", "multi": false, "values": [["Less ice", 0], ["Regular ice", 0], ["Extra ice", 0]]},
            "sweetness":   {"label": "Sweetness", "multi": false, "values": [["50%", 0], ["100%", 0], ["120%", 0]]},
            "toppings":    {"label": "Toppings & add-ons", "multi": true, "values": [["Extra sea-salt cream", 3000], ["Caramel drizzle", 2000], ["Cookie crumble", 2500]]}
        }'::jsonb,
        '{"fixture": "gate1_option_b_sample", "synthetic": true}'::jsonb
    ),
    (
        'matcha', 'matcha-series', 2, 'Classic Matcha Latte', 15500,
        '{
            "temperature": {"label": "Temperature", "multi": false, "values": [["Iced", 0], ["Hot", 0]]},
            "size":        {"label": "Cup size", "multi": false, "values": [["Regular 12 oz", 0], ["Upsize 16 oz", 2500]]},
            "milk":        {"label": "Milk choice", "multi": false, "values": [["Whole milk", 0], ["Oat milk", 2500], ["Soy milk", 2000], ["Almond milk", 2500]]},
            "ice":         {"label": "Ice level", "multi": false, "values": [["Less ice", 0], ["Regular ice", 0], ["Extra ice", 0]]},
            "sweetness":   {"label": "Sweetness", "multi": false, "values": [["50%", 0], ["100%", 0], ["120%", 0]]},
            "toppings":    {"label": "Toppings & add-ons", "multi": true, "values": [["Extra sea-salt cream", 3000], ["Caramel drizzle", 2000], ["Cookie crumble", 2500]]}
        }'::jsonb,
        '{"fixture": "gate1_option_b_sample", "synthetic": true}'::jsonb
    ),
    (
        'chocolate', 'non-coffee', 3, 'Iced Dark Chocolate', 13000,
        '{
            "temperature": {"label": "Temperature", "multi": false, "values": [["Iced", 0], ["Hot", 0]]},
            "size":        {"label": "Cup size", "multi": false, "values": [["Regular 12 oz", 0], ["Upsize 16 oz", 2500]]},
            "milk":        {"label": "Milk choice", "multi": false, "values": [["Whole milk", 0], ["Oat milk", 2500], ["Soy milk", 2000], ["Almond milk", 2500]]},
            "ice":         {"label": "Ice level", "multi": false, "values": [["Less ice", 0], ["Regular ice", 0], ["Extra ice", 0]]},
            "sweetness":   {"label": "Sweetness", "multi": false, "values": [["50%", 0], ["100%", 0], ["120%", 0]]},
            "toppings":    {"label": "Toppings & add-ons", "multi": true, "values": [["Extra sea-salt cream", 3000], ["Caramel drizzle", 2000], ["Cookie crumble", 2500]]}
        }'::jsonb,
        '{"fixture": "gate1_option_b_sample", "synthetic": true}'::jsonb
    ),
    (
        'ube-frappe', 'frappes', 4, 'Ube Cream Frappé', 15500,
        '{
            "size":      {"label": "Cup size", "multi": false, "values": [["Regular 12 oz", 0], ["Upsize 16 oz", 2500]]},
            "milk":      {"label": "Milk choice", "multi": false, "values": [["Whole milk", 0], ["Oat milk", 2500], ["Soy milk", 2000], ["Almond milk", 2500]]},
            "sweetness": {"label": "Sweetness", "multi": false, "values": [["50%", 0], ["100%", 0], ["120%", 0]]},
            "toppings":  {"label": "Toppings & add-ons", "multi": true, "values": [["Extra sea-salt cream", 3000], ["Caramel drizzle", 2000], ["Cookie crumble", 2500]]}
        }'::jsonb,
        '{"fixture": "gate1_option_b_sample", "synthetic": true}'::jsonb
    ),
    (
        'croissant', 'bakehouse', 5, 'Butter Croissant', 9500,
        '{
            "serving": {"label": "Serving preference", "multi": false, "values": [["As served", 0], ["Warmed", 0]]}
        }'::jsonb,
        '{"fixture": "gate1_option_b_sample", "synthetic": true}'::jsonb
    ),
    (
        'tiramisu', 'bakehouse', 6, 'Classic Espresso Tiramisu', 17500,
        '{}'::jsonb,
        '{"fixture": "gate1_option_b_sample", "synthetic": true}'::jsonb
    )
ON CONFLICT (product_slug) DO NOTHING;

-- 5. Branch stock (21 rows: starting from 30 units, net of the 3 deterministic orders below)
INSERT INTO branch_stock (branch_code, product_slug, quantity)
SELECT
    b.branch_code,
    p.product_slug,
    CASE
        WHEN b.branch_code = 'sta-mesa'    AND p.product_slug = 'spanish'    THEN 29
        WHEN b.branch_code = 'sta-mesa'    AND p.product_slug = 'croissant'  THEN 28
        WHEN b.branch_code = 'valenzuela'  AND p.product_slug = 'matcha'     THEN 29
        WHEN b.branch_code = 'quezon-city' AND p.product_slug = 'tiramisu'   THEN 29
        WHEN b.branch_code = 'quezon-city' AND p.product_slug = 'ube-frappe' THEN 29
        ELSE 30
    END
FROM branches AS b
CROSS JOIN products AS p
ON CONFLICT (branch_code, product_slug) DO NOTHING;

-- 6. Three deterministic synthetic pickup orders (2 logged-in user orders + 1 guest order)
INSERT INTO pickup_orders (
    order_id, request_hash, user_id, guest_receipt_token_hash,
    branch_code, pickup_at, total_cents, is_synthetic, created_at
) VALUES
    -- Order 1: Logged-in user Ana at Sta. Mesa (30m pickup; guest_receipt_token_hash IS NULL)
    (
        '11111111-2026-4112-8001-000000000001'::uuid,
        encode(sha256('gate1-option-b-order-1'::bytea), 'hex'),
        '11111111-1111-4111-8111-000000000001'::uuid,
        NULL,
        'sta-mesa',
        '2026-11-28T08:30:00+08:00'::timestamptz,
        39000,
        true,
        '2026-11-28T08:00:00+08:00'::timestamptz
    ),
    -- Order 2: Guest checkout (user_id IS NULL, 64-char SHA-256 guest_receipt_token_hash, ASAP)
    (
        '11111111-2026-4112-8001-000000000002'::uuid,
        encode(sha256('gate1-option-b-order-2'::bytea), 'hex'),
        NULL,
        encode(sha256('gate1-option-b-guest-token-order-2'::bytea), 'hex'),
        'valenzuela',
        '2026-11-28T09:15:00+08:00'::timestamptz,
        20000,
        true,
        '2026-11-28T09:15:00+08:00'::timestamptz
    ),
    -- Order 3: Logged-in user Ben at Quezon City (60m pickup; guest_receipt_token_hash IS NULL)
    (
        '11111111-2026-4112-8001-000000000003'::uuid,
        encode(sha256('gate1-option-b-order-3'::bytea), 'hex'),
        '11111111-1111-4111-8111-000000000002'::uuid,
        NULL,
        'quezon-city',
        '2026-11-28T15:00:00+08:00'::timestamptz,
        35000,
        true,
        '2026-11-28T14:00:00+08:00'::timestamptz
    )
ON CONFLICT (order_id) DO NOTHING;

-- 7. Order line items (1-based line_number + purchase-time product, price & selected_options snapshots)
INSERT INTO order_items (order_id, line_number, product_slug, product_name, quantity, unit_price_cents, selected_options) VALUES
    -- Order 1 (Ana, Sta. Mesa): 1x Iced Spanish (11500 + 2500 + 2500 + 3500 = 20000) + 2x Butter Croissant (9500 * 2 = 19000) = 39000
    (
        '11111111-2026-4112-8001-000000000001'::uuid, 1, 'spanish', 'Spanish Condensed Latte', 1, 20000,
        '{"temperature": "Iced", "size": "Upsize 16 oz", "milk": "Oat milk", "shots": "Extra shot", "ice": "Regular ice", "sweetness": "100%"}'::jsonb
    ),
    (
        '11111111-2026-4112-8001-000000000001'::uuid, 2, 'croissant', 'Butter Croissant', 2, 9500,
        '{"serving": "Warmed"}'::jsonb
    ),
    -- Order 2 (Guest, Valenzuela): 1x Hot Matcha (no ice; multi-select toppings; 15500 + 2000 + 2500 = 20000)
    (
        '11111111-2026-4112-8001-000000000002'::uuid, 1, 'matcha', 'Classic Matcha Latte', 1, 20000,
        '{"temperature": "Hot", "size": "Regular 12 oz", "milk": "Whole milk", "sweetness": "50%", "toppings": ["Caramel drizzle", "Cookie crumble"]}'::jsonb
    ),
    -- Order 3 (Ben, Quezon City): 1x Tiramisu ({} options = 17500) + 1x Ube Frappe (15500 + 2000 = 17500) = 35000
    (
        '11111111-2026-4112-8001-000000000003'::uuid, 1, 'tiramisu', 'Classic Espresso Tiramisu', 1, 17500,
        '{}'::jsonb
    ),
    (
        '11111111-2026-4112-8001-000000000003'::uuid, 2, 'ube-frappe', 'Ube Cream Frappé', 1, 17500,
        '{"size": "Regular 12 oz", "milk": "Soy milk", "sweetness": "100%"}'::jsonb
    )
ON CONFLICT (order_id, line_number) DO NOTHING;

COMMIT;

-- Summary row counts after seeding
SELECT 'branch_stock'   AS table_name, count(*) AS row_count FROM branch_stock
UNION ALL SELECT 'branches',      count(*) FROM branches
UNION ALL SELECT 'order_items',   count(*) FROM order_items
UNION ALL SELECT 'pickup_orders', count(*) FROM pickup_orders
UNION ALL SELECT 'products',      count(*) FROM products
UNION ALL SELECT 'user_sessions', count(*) FROM user_sessions
UNION ALL SELECT 'users',         count(*) FROM users
ORDER BY table_name;

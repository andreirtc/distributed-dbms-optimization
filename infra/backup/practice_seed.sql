-- ============================================================================
-- Gate 0 Small-Database Backup & Restore Practice Fixture (Windows 4 - Rei)
-- ============================================================================
-- IMPORTANT:
-- 1. This is a DISPOSABLE local practice fixture for Gate 0 ONLY.
-- 2. It is NOT the approved shared project ERD/schema (Gate 1).
-- 3. All values are clearly labeled synthetic coffee-shop practice records.
-- ============================================================================

BEGIN;

DROP TABLE IF EXISTS practice_orders;
DROP TABLE IF EXISTS practice_menu_items;

CREATE TABLE practice_menu_items (
    item_id        INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sku            VARCHAR(24) NOT NULL UNIQUE,
    item_name      VARCHAR(100) NOT NULL,
    category       VARCHAR(40) NOT NULL,
    unit_price_php NUMERIC(8, 2) NOT NULL CHECK (unit_price_php > 0),
    is_synthetic   BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE practice_orders (
    order_id       INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_code     VARCHAR(32) NOT NULL UNIQUE,
    item_id        INTEGER NOT NULL REFERENCES practice_menu_items(item_id),
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_php NUMERIC(8, 2) NOT NULL CHECK (unit_price_php > 0),
    total_php      NUMERIC(10, 2) NOT NULL CHECK (total_php = quantity * unit_price_php),
    ordered_at     TIMESTAMPTZ NOT NULL,
    is_synthetic   BOOLEAN NOT NULL DEFAULT TRUE
);

INSERT INTO practice_menu_items (sku, item_name, category, unit_price_php, is_synthetic) VALUES
    ('PRAC-DRK-001', 'Synthetic Espresso',         'Coffee',    110.00, TRUE),
    ('PRAC-DRK-002', 'Synthetic Iced Oat Latte',   'Coffee',    165.00, TRUE),
    ('PRAC-DRK-003', 'Synthetic Matcha Latte',     'Tea',       175.00, TRUE),
    ('PRAC-PST-001', 'Synthetic Butter Croissant', 'Bakehouse', 120.00, TRUE),
    ('PRAC-PST-002', 'Synthetic Banana Muffin',    'Bakehouse',  95.00, TRUE);

INSERT INTO practice_orders (order_code, item_id, quantity, unit_price_php, total_php, ordered_at, is_synthetic) VALUES
    ('PRAC-ORD-1001', 1, 2, 110.00, 220.00, '2026-11-20 08:15:00+08', TRUE),
    ('PRAC-ORD-1002', 2, 1, 165.00, 165.00, '2026-11-20 08:30:00+08', TRUE),
    ('PRAC-ORD-1003', 4, 3, 120.00, 360.00, '2026-11-20 09:05:00+08', TRUE),
    ('PRAC-ORD-1004', 3, 2, 175.00, 350.00, '2026-11-20 09:40:00+08', TRUE);

COMMIT;

-- Read-only verification summary
SELECT
    'practice_menu_items' AS table_name,
    COUNT(*) AS row_count,
    NULL::NUMERIC(10,2) AS sum_total_php
FROM practice_menu_items
UNION ALL
SELECT
    'practice_orders' AS table_name,
    COUNT(*) AS row_count,
    COALESCE(SUM(total_php), 0.00) AS sum_total_php
FROM practice_orders
ORDER BY table_name;

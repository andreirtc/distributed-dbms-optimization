-- Repeatable negative-constraint verification script for PostgreSQL 18 (Gate 1 — Issue #3).
-- Run AFTER applying migration 20261207_0001 and loading schema/fixtures/sample_pickup_seed.sql.
-- Each sub-block attempts an invalid write inside a savepoint and asserts PostgreSQL rejects it
-- with the exact expected SQLSTATE. Ends with ROLLBACK so zero rows are modified.

BEGIN;

DO $$
BEGIN
    -- Test 1: Foreign key rejects unknown category ID (3NF protection)
    BEGIN
        INSERT INTO products (slug, category, position, name, price_cents, presentation)
        VALUES ('bad-cat-item', 99, 99, 'Invalid Category Item', 10000, '{}'::jsonb);
        RAISE EXCEPTION 'FAIL Test 1: expected foreign_key_violation for unknown category 99';
    EXCEPTION WHEN foreign_key_violation THEN
        RAISE NOTICE 'PASS Test 1: unknown category FK rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 2: CHECK constraint rejects zero/negative product price
    BEGIN
        INSERT INTO products (slug, category, position, name, price_cents, presentation)
        VALUES ('zero-price-item', 0, 98, 'Zero Price Item', 0, '{}'::jsonb);
        RAISE EXCEPTION 'FAIL Test 2: expected check_violation for price_cents = 0';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 2: non-positive price_cents rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 3: CHECK constraint rejects negative branch stock
    BEGIN
        UPDATE branch_stock
        SET quantity = -1
        WHERE branch_code = 'sta-mesa' AND product_slug = 'spanish';
        RAISE EXCEPTION 'FAIL Test 3: expected check_violation for negative branch_stock.quantity';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 3: negative branch_stock rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 4: CHECK constraint rejects pickup_at earlier than created_at
    BEGIN
        INSERT INTO pickup_orders (order_id, request_hash, branch_code, pickup_at, total_cents, is_synthetic, created_at)
        VALUES (
            '22222222-2026-4112-8001-000000000001'::uuid,
            repeat('b', 64),
            'sta-mesa',
            '2026-11-28T07:59:00+08:00'::timestamptz,
            9500,
            true,
            '2026-11-28T08:00:00+08:00'::timestamptz
        );
        RAISE EXCEPTION 'FAIL Test 4: expected check_violation for pickup_at < created_at';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 4: pickup_at < created_at rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 5: CHECK constraint rejects non-64-char SHA-256 request_hash
    BEGIN
        INSERT INTO pickup_orders (order_id, request_hash, branch_code, pickup_at, total_cents, is_synthetic, created_at)
        VALUES (
            '22222222-2026-4112-8001-000000000002'::uuid,
            'too-short-hash',
            'sta-mesa',
            '2026-11-28T08:30:00+08:00'::timestamptz,
            9500,
            true,
            '2026-11-28T08:00:00+08:00'::timestamptz
        );
        RAISE EXCEPTION 'FAIL Test 5: expected check_violation for invalid request_hash length';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 5: invalid request_hash length rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 6: CHECK constraint rejects line item quantity outside 1..12
    BEGIN
        INSERT INTO order_items (order_id, line_number, product_slug, product_name, quantity, unit_price_cents)
        VALUES (
            '11111111-2026-4112-8001-000000000001'::uuid,
            9,
            'croissant',
            'Butter Croissant',
            13,
            9500
        );
        RAISE EXCEPTION 'FAIL Test 6: expected check_violation for quantity = 13';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 6: out-of-range order_items.quantity rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 7: Composite FK rejects non-existent (group_code, choice_number)
    BEGIN
        INSERT INTO order_item_options (order_id, line_number, group_code, choice_number, choice_label, surcharge_cents)
        VALUES (
            '11111111-2026-4112-8001-000000000001'::uuid,
            1,
            'serving',
            99,
            'Ghost Option',
            0
        );
        RAISE EXCEPTION 'FAIL Test 7: expected foreign_key_violation for unknown (group_code, choice_number)';
    EXCEPTION WHEN foreign_key_violation THEN
        RAISE NOTICE 'PASS Test 7: invalid composite option_choices FK rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 8: ON DELETE RESTRICT protects products referenced by historical receipts/stock
    -- PostgreSQL raises SQLSTATE 23001 (restrict_violation) for RESTRICT foreign keys
    BEGIN
        DELETE FROM products WHERE slug = 'spanish';
        RAISE EXCEPTION 'FAIL Test 8: expected restrict_violation when deleting referenced product';
    EXCEPTION WHEN restrict_violation THEN
        RAISE NOTICE 'PASS Test 8: ON DELETE RESTRICT protected referenced product (SQLSTATE %)', SQLSTATE;
    END;

    RAISE NOTICE 'ALL 8 NEGATIVE CONSTRAINT TESTS PASSED.';
END $$;

ROLLBACK;

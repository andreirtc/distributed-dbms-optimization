-- Repeatable constraint & ASAP single-clock verification script for Option B (PostgreSQL 18).
-- Run AFTER applying migration 20261207_0001 and loading schema/fixtures/sample_pickup_seed.sql.
-- Tests 1–11 assert PostgreSQL rejects invalid writes with the exact expected SQLSTATE.
-- Test 12 asserts a guest ASAP order using single-clock SQL (`now() + make_interval(mins => 0)`
-- with `created_at DEFAULT now()`) SUCCEEDS cleanly. Ends with ROLLBACK so zero rows change.

BEGIN;

DO $$
BEGIN
    -- Test 1: UNIQUE constraint rejects duplicate users.email
    BEGIN
        INSERT INTO users (user_id, email, password_hash, full_name, is_synthetic)
        VALUES (
            '99999999-1111-4111-8111-000000000001'::uuid,
            'ana.demo@example.com',
            '$argon2id$v=19$m=65536,t=3,p=4$DUPTEST000000000000001$PlaceholderHash0000000000000000000000001',
            'Duplicate Email User',
            true
        );
        RAISE EXCEPTION 'FAIL Test 1: expected unique_violation for duplicate users.email';
    EXCEPTION WHEN unique_violation THEN
        RAISE NOTICE 'PASS Test 1: duplicate users.email rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 2: CHECK constraint rejects short/blank plaintext password_hash
    BEGIN
        INSERT INTO users (user_id, email, password_hash, full_name, is_synthetic)
        VALUES (
            '99999999-1111-4111-8111-000000000002'::uuid,
            'shortpass@example.com',
            '1234',
            'Short Password User',
            true
        );
        RAISE EXCEPTION 'FAIL Test 2: expected check_violation for short password_hash';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 2: short password_hash rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 3: CHECK constraint rejects user_sessions with expires_at <= created_at
    BEGIN
        INSERT INTO user_sessions (session_id, user_id, token_hash, expires_at, created_at)
        VALUES (
            '99999999-2222-4222-8222-000000000001'::uuid,
            '11111111-1111-4111-8111-000000000001'::uuid,
            repeat('c', 64),
            '2026-11-28T07:00:00+08:00'::timestamptz,
            '2026-11-28T08:00:00+08:00'::timestamptz
        );
        RAISE EXCEPTION 'FAIL Test 3: expected check_violation for expires_at <= created_at';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 3: expired session timestamp rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 4: CHECK constraint rejects zero/negative product price
    BEGIN
        INSERT INTO products (product_slug, category, position, name, price_cents)
        VALUES ('zero-price-item', 'coffee', 98, 'Zero Price Item', 0);
        RAISE EXCEPTION 'FAIL Test 4: expected check_violation for price_cents = 0';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 4: non-positive price_cents rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 5: CHECK constraint rejects non-object JSONB in products.options_json
    BEGIN
        INSERT INTO products (product_slug, category, position, name, price_cents, options_json)
        VALUES ('bad-json-item', 'coffee', 97, 'Bad JSON Options', 10000, '["not","an","object"]'::jsonb);
        RAISE EXCEPTION 'FAIL Test 5: expected check_violation for non-object options_json';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 5: non-object options_json rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 6: CHECK constraint rejects negative branch stock
    BEGIN
        UPDATE branch_stock
        SET quantity = -1
        WHERE branch_code = 'sta-mesa' AND product_slug = 'spanish';
        RAISE EXCEPTION 'FAIL Test 6: expected check_violation for negative branch_stock.quantity';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 6: negative branch_stock rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 7: Foreign key rejects unknown user_id on pickup_orders
    BEGIN
        INSERT INTO pickup_orders (order_id, request_hash, user_id, branch_code, pickup_at, total_cents, is_synthetic, created_at)
        VALUES (
            '99999999-2026-4112-8001-000000000001'::uuid,
            repeat('a', 64),
            '99999999-9999-4999-8999-999999999999'::uuid,
            'sta-mesa',
            '2026-11-28T08:30:00+08:00'::timestamptz,
            9500,
            true,
            '2026-11-28T08:00:00+08:00'::timestamptz
        );
        RAISE EXCEPTION 'FAIL Test 7: expected foreign_key_violation for unknown user_id';
    EXCEPTION WHEN foreign_key_violation THEN
        RAISE NOTICE 'PASS Test 7: unknown user_id FK rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 8: CHECK constraint rejects pickup_at earlier than created_at
    BEGIN
        INSERT INTO pickup_orders (order_id, request_hash, user_id, branch_code, pickup_at, total_cents, is_synthetic, created_at)
        VALUES (
            '99999999-2026-4112-8001-000000000002'::uuid,
            repeat('b', 64),
            NULL,
            'sta-mesa',
            '2026-11-28T07:59:00+08:00'::timestamptz,
            9500,
            true,
            '2026-11-28T08:00:00+08:00'::timestamptz
        );
        RAISE EXCEPTION 'FAIL Test 8: expected check_violation for pickup_at < created_at';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 8: pickup_at < created_at rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 9: CHECK constraint rejects 0-based line_number or out-of-range quantity
    BEGIN
        INSERT INTO order_items (order_id, line_number, product_slug, product_name, quantity, unit_price_cents)
        VALUES (
            '11111111-2026-4112-8001-000000000001'::uuid,
            0,
            'croissant',
            'Butter Croissant',
            1,
            9500
        );
        RAISE EXCEPTION 'FAIL Test 9: expected check_violation for line_number = 0';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 9: non-positive line_number rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 10: ON DELETE RESTRICT protects products referenced by historical receipts/stock
    -- PostgreSQL raises SQLSTATE 23001 (restrict_violation) for RESTRICT foreign keys
    BEGIN
        DELETE FROM products WHERE product_slug = 'spanish';
        RAISE EXCEPTION 'FAIL Test 10: expected restrict_violation when deleting referenced product';
    EXCEPTION WHEN restrict_violation THEN
        RAISE NOTICE 'PASS Test 10: ON DELETE RESTRICT protected referenced product (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 11: CHECK constraint rejects non-64-char guest_receipt_token_hash when provided
    BEGIN
        INSERT INTO pickup_orders (
            order_id, request_hash, user_id, guest_receipt_token_hash,
            branch_code, pickup_at, total_cents, is_synthetic, created_at
        )
        VALUES (
            '99999999-2026-4112-8001-000000000010'::uuid,
            repeat('e', 64),
            NULL,
            'too-short-guest-token',
            'sta-mesa',
            '2026-11-28T08:30:00+08:00'::timestamptz,
            9500,
            true,
            '2026-11-28T08:00:00+08:00'::timestamptz
        );
        RAISE EXCEPTION 'FAIL Test 11: expected check_violation for invalid guest_receipt_token_hash length';
    EXCEPTION WHEN check_violation THEN
        RAISE NOTICE 'PASS Test 11: invalid guest_receipt_token_hash length rejected (SQLSTATE %)', SQLSTATE;
    END;

    -- Test 12 (Positive single-clock ASAP test — Codex P2 & Rei review):
    -- Guest ASAP order omitting created_at (DEFAULT now()) while computing pickup_at
    -- from Primary PostgreSQL's transaction-constant now() + make_interval(mins => 0),
    -- with a valid 64-char guest_receipt_token_hash.
    INSERT INTO pickup_orders (
        order_id, request_hash, user_id, guest_receipt_token_hash,
        branch_code, pickup_at, total_cents, is_synthetic
    )
    VALUES (
        '99999999-2026-4112-8001-000000000011'::uuid,
        repeat('f', 64),
        NULL,
        repeat('d', 64),
        'sta-mesa',
        now() + make_interval(mins => 0),
        9500,
        true
    );
    RAISE NOTICE 'PASS Test 12: single-clock guest ASAP order with 64-char guest token hash accepted (now() + 0m == DEFAULT now())';

    RAISE NOTICE 'ALL 12 CONSTRAINT & ASAP SINGLE-CLOCK TESTS PASSED.';
END $$;

ROLLBACK;

-- ============================================================================
-- Replica B (Windows 4 - Rei) verification, run ON THE REPLICA as a superuser:
--   psql -h 127.0.0.1 -U postgres -d coffee_db -v ON_ERROR_STOP=1 -f infra\replication\replica-b\verify_replica_b.sql
-- Read-only: changes nothing (the write-denial test runs inside a rolled-back transaction).
-- Every check prints "PASS ..." or raises an error naming what is wrong.
-- Compare the row counts at the end with verify_primary_side.sql on the primary.
-- ============================================================================
\set ON_ERROR_STOP on

-- 1. Version, migration head and the 3 Gate 3 indexes (DDL is NOT replicated, so this node migrates itself)
DO $$
DECLARE
    v_ver int := current_setting('server_version_num')::int;
    v_rev text;
    v_bad int;
BEGIN
    IF v_ver < 180000 THEN
        RAISE EXCEPTION 'FAIL 1: PostgreSQL % is not 18.x (team standard)', current_setting('server_version');
    END IF;
    SELECT version_num INTO v_rev FROM alembic_version;
    IF v_rev IS DISTINCT FROM '20261218_0002' THEN
        RAISE EXCEPTION 'FAIL 1: alembic revision is %, expected 20261218_0002 (run alembic upgrade head on this node)', v_rev;
    END IF;
    SELECT count(*) INTO v_bad FROM (VALUES
        ('idx_pickup_orders_branch_created'), ('idx_pickup_orders_user_created_id'), ('idx_order_items_product_slug')
    ) AS e(n) WHERE NOT EXISTS (
        SELECT 1 FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid
        WHERE c.relname = e.n AND i.indisvalid AND i.indisready);
    IF v_bad <> 0 THEN
        RAISE EXCEPTION 'FAIL 1: % of the 3 Gate 3 indexes are missing or invalid on this node', v_bad;
    END IF;
    RAISE NOTICE 'PASS 1: PostgreSQL %, alembic 20261218_0002, 3 Gate 3 indexes valid', current_setting('server_version');
END $$;

-- 2. Subscription exists, is enabled and points at coffee_pub
DO $$
DECLARE s record;
BEGIN
    SELECT * INTO s FROM pg_subscription WHERE subname = 'sub_replica_b';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'FAIL 2: subscription sub_replica_b does not exist';
    END IF;
    IF NOT s.subenabled THEN
        RAISE EXCEPTION 'FAIL 2: subscription sub_replica_b is disabled';
    END IF;
    IF s.subpublications <> ARRAY['coffee_pub']::text[] THEN
        RAISE EXCEPTION 'FAIL 2: subscription publications are %, expected {coffee_pub}', s.subpublications;
    END IF;
    RAISE NOTICE 'PASS 2: subscription sub_replica_b enabled on coffee_pub';
END $$;

-- 3. Initial copy finished for exactly the 6 domain tables (srsubstate r = ready)
DO $$
DECLARE v_total int; v_ready int; v_names text;
BEGIN
    SELECT count(*), count(*) FILTER (WHERE srsubstate = 'r'),
           string_agg(srrelid::regclass::text, ', ' ORDER BY srrelid::regclass::text)
      INTO v_total, v_ready, v_names
      FROM pg_subscription_rel r JOIN pg_subscription s ON s.oid = r.srsubid
     WHERE s.subname = 'sub_replica_b';
    IF v_total <> 6 THEN
        RAISE EXCEPTION 'FAIL 3: % tables in the subscription (expected 6): %', v_total, v_names;
    END IF;
    IF v_ready <> 6 THEN
        RAISE EXCEPTION 'FAIL 3: only %/6 tables are ready (initial copy still running or stuck)', v_ready;
    END IF;
    RAISE NOTICE 'PASS 3: 6/6 tables ready (%)', v_names;
END $$;

-- 4. The apply worker is running and has heard from the primary recently
DO $$
DECLARE s record;
BEGIN
    SELECT * INTO s FROM pg_stat_subscription WHERE subname = 'sub_replica_b' AND relid IS NULL;
    IF NOT FOUND OR s.pid IS NULL THEN
        RAISE EXCEPTION 'FAIL 4: no running apply worker for sub_replica_b (check the PostgreSQL log, pg_hba.conf and firewall on the primary)';
    END IF;
    IF s.last_msg_receipt_time IS NULL OR s.last_msg_receipt_time < now() - interval '30 seconds' THEN
        RAISE EXCEPTION 'FAIL 4: last message from the primary was at % (more than 30 s ago)', s.last_msg_receipt_time;
    END IF;
    RAISE NOTICE 'PASS 4: apply worker pid % running, last message %', s.pid, s.last_msg_receipt_time;
END $$;

-- 5. coffee_readonly can read but cannot write (runs in a transaction that is rolled back)
BEGIN;
DO $$
DECLARE v_n bigint; v_denied boolean := false;
BEGIN
    SET LOCAL ROLE coffee_readonly;
    SELECT count(*) INTO v_n FROM products;
    IF v_n = 0 THEN
        RAISE EXCEPTION 'FAIL 5: coffee_readonly sees 0 products (replication not caught up?)';
    END IF;
    BEGIN
        UPDATE products SET name = name WHERE false;
    EXCEPTION WHEN insufficient_privilege OR read_only_sql_transaction THEN
        v_denied := true;
    END;
    IF NOT v_denied THEN
        RAISE EXCEPTION 'FAIL 5: coffee_readonly was allowed to UPDATE products';
    END IF;
    RAISE NOTICE 'PASS 5: coffee_readonly reads % products and is refused writes', v_n;
END $$;
ROLLBACK;

-- 6. user_sessions is NOT replicated (primary-only), so it must be empty here
DO $$
DECLARE v_n bigint;
BEGIN
    SELECT count(*) INTO v_n FROM user_sessions;
    IF v_n <> 0 THEN
        RAISE EXCEPTION 'FAIL 6: user_sessions has % rows on the replica (something wrote here directly)', v_n;
    END IF;
    RAISE NOTICE 'PASS 6: user_sessions is empty (primary-only table)';
END $$;

-- Row counts: run verify_primary_side.sql on the primary and compare these numbers
SELECT 'users' AS "table", count(*) AS replica_rows FROM users
UNION ALL SELECT 'branches', count(*) FROM branches
UNION ALL SELECT 'products', count(*) FROM products
UNION ALL SELECT 'branch_stock', count(*) FROM branch_stock
UNION ALL SELECT 'pickup_orders', count(*) FROM pickup_orders
UNION ALL SELECT 'order_items', count(*) FROM order_items
ORDER BY 1;

SELECT 'ALL 6 REPLICA B CHECKS PASSED' AS result;

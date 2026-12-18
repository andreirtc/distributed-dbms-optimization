-- ============================================================================
-- Read-Only Verification Checks for Replica A (MacBook M2 — Diane)
-- Run on local `coffee_db` after `setup_replica_a.sh` (Gate 4):
--   /opt/homebrew/opt/postgresql@18/bin/psql -v ON_ERROR_STOP=1 -h localhost -p 5432 -d coffee_db -f infra/replication/replica-a/verify_replica_a.sql
-- ============================================================================

DO $$
DECLARE
    v_major integer := current_setting('server_version_num')::integer / 10000;
    v_rev text;
    v_idx_count integer;
    v_sub_enabled boolean;
    v_ready_count integer;
    v_worker_pid integer;
    v_ro_default boolean;
    v_session_count bigint;
BEGIN
    -- 1. PostgreSQL 18 check
    IF v_major = 18 THEN
        RAISE NOTICE 'PASS [1/6] PostgreSQL major version is %', v_major;
    ELSE
        RAISE EXCEPTION 'FAIL [1/6] Expected PostgreSQL 18, got major version %', v_major;
    END IF;

    -- 2. Alembic head (20261218_0002) & 3 valid Gate 3 B-Tree indexes
    SELECT version_num INTO v_rev FROM public.alembic_version LIMIT 1;
    SELECT count(*) INTO v_idx_count
    FROM pg_class c
    JOIN pg_index i ON i.indexrelid = c.oid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relname IN (
          'idx_pickup_orders_branch_created',
          'idx_pickup_orders_user_created_id',
          'idx_order_items_product_slug'
      )
      AND i.indisvalid
      AND i.indisready;

    IF v_rev = '20261218_0002' AND v_idx_count = 3 THEN
        RAISE NOTICE 'PASS [2/6] Alembic revision is % with 3/3 valid Gate 3 indexes', v_rev;
    ELSE
        RAISE EXCEPTION 'FAIL [2/6] Expected Alembic 20261218_0002 + 3 valid indexes (got rev=%, indexes=%)', v_rev, v_idx_count;
    END IF;

    -- 3. Subscription enabled
    SELECT s.subenabled INTO v_sub_enabled
    FROM pg_subscription s
    JOIN pg_database d ON d.oid = s.subdbid
    WHERE d.datname = current_database()
      AND s.subname = 'sub_replica_a';

    IF COALESCE(v_sub_enabled, false) THEN
        RAISE NOTICE 'PASS [3/6] Subscription sub_replica_a is enabled';
    ELSE
        RAISE EXCEPTION 'FAIL [3/6] Subscription sub_replica_a is missing or disabled';
    END IF;

    -- 4. All 6 domain tables synced ('r' = ready)
    SELECT count(*) INTO v_ready_count
    FROM pg_subscription_rel sr
    JOIN pg_subscription s ON s.oid = sr.srsubid
    JOIN pg_database d ON d.oid = s.subdbid
    WHERE d.datname = current_database()
      AND s.subname = 'sub_replica_a'
      AND sr.srsubstate = 'r';

    IF v_ready_count = 6 THEN
        RAISE NOTICE 'PASS [4/6] All 6/6 replicated domain tables are in ready (r) state';
    ELSE
        RAISE EXCEPTION 'FAIL [4/6] Expected 6/6 ready tables on sub_replica_a, got %', v_ready_count;
    END IF;

    -- 5. Active logical replication apply worker
    SELECT pid INTO v_worker_pid
    FROM pg_stat_subscription
    WHERE subname = 'sub_replica_a'
      AND relid IS NULL;

    IF v_worker_pid IS NOT NULL THEN
        RAISE NOTICE 'PASS [5/6] Apply worker active for sub_replica_a (pid=%)', v_worker_pid;
    ELSE
        RAISE EXCEPTION 'FAIL [5/6] No active apply worker found in pg_stat_subscription for sub_replica_a';
    END IF;

    -- 6. coffee_readonly default_transaction_read_only = on & user_sessions empty
    SELECT ('default_transaction_read_only=on' = ANY(s.setconfig)) INTO v_ro_default
    FROM pg_db_role_setting s
    JOIN pg_roles r ON r.oid = s.setrole
    WHERE r.rolname = 'coffee_readonly'
      AND s.setdatabase = 0;

    SELECT count(*) INTO v_session_count FROM public.user_sessions;

    IF COALESCE(v_ro_default, false) AND v_session_count = 0 THEN
        RAISE NOTICE 'PASS [6/6] coffee_readonly defaults to read-only and user_sessions is empty (Primary-only)';
    ELSE
        RAISE EXCEPTION 'FAIL [6/6] Check coffee_readonly (%) and user_sessions row count (%)', v_ro_default, v_session_count;
    END IF;
END $$;

-- Current row counts on Replica A (compare with Primary)
SELECT 'users' AS table_name, count(*) AS row_count FROM public.users
UNION ALL SELECT 'branches', count(*) FROM public.branches
UNION ALL SELECT 'products', count(*) FROM public.products
UNION ALL SELECT 'branch_stock', count(*) FROM public.branch_stock
UNION ALL SELECT 'pickup_orders', count(*) FROM public.pickup_orders
UNION ALL SELECT 'order_items', count(*) FROM public.order_items
UNION ALL SELECT 'user_sessions (primary-only)', count(*) FROM public.user_sessions
ORDER BY table_name;

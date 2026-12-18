-- ============================================================================
-- Primary-side Replica B check, run ON THE PRIMARY (Windows 3, Michell) as a superuser
-- or a member of pg_monitor:
--   psql -h 127.0.0.1 -U postgres -d coffee_db -v ON_ERROR_STOP=1 -f infra\replication\replica-b\verify_primary_side.sql
-- Read-only. Proves Replica B is streaming with ~0 lag, that the publication covers
-- exactly the 6 domain tables, and that WAL retention is capped.
-- ============================================================================
\set ON_ERROR_STOP on

-- 1. Settings that logical replication needs
DO $$
BEGIN
    IF current_setting('wal_level') <> 'logical' THEN
        RAISE EXCEPTION 'FAIL 1: wal_level is %, must be logical (restart required)', current_setting('wal_level');
    END IF;
    IF current_setting('max_slot_wal_keep_size') = '-1' THEN
        RAISE EXCEPTION 'FAIL 1: max_slot_wal_keep_size is unlimited (-1): a stopped replica can fill this disk with WAL';
    END IF;
    RAISE NOTICE 'PASS 1: wal_level=logical, max_slot_wal_keep_size=%', current_setting('max_slot_wal_keep_size');
END $$;

-- 2. Publication coffee_pub = exactly the 6 domain tables
DO $$
DECLARE v_names text;
BEGIN
    SELECT string_agg(tablename, ', ' ORDER BY tablename) INTO v_names
      FROM pg_publication_tables WHERE pubname = 'coffee_pub';
    IF v_names IS DISTINCT FROM 'branch_stock, branches, order_items, pickup_orders, products, users' THEN
        RAISE EXCEPTION 'FAIL 2: coffee_pub publishes [%] (expected the 6 domain tables, without user_sessions or alembic_version)', v_names;
    END IF;
    RAISE NOTICE 'PASS 2: coffee_pub = %', v_names;
END $$;

-- 3. Replica B's slot is active and not at risk of losing WAL
DO $$
DECLARE r record;
BEGIN
    SELECT * INTO r FROM pg_replication_slots WHERE slot_name = 'sub_replica_b';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'FAIL 3: no replication slot sub_replica_b (subscription not created yet?)';
    END IF;
    IF NOT r.active THEN
        RAISE EXCEPTION 'FAIL 3: slot sub_replica_b is not active (Replica B is down or disconnected)';
    END IF;
    IF r.wal_status NOT IN ('reserved', 'extended') THEN
        RAISE EXCEPTION 'FAIL 3: slot wal_status is % (WAL at risk)', r.wal_status;
    END IF;
    RAISE NOTICE 'PASS 3: slot sub_replica_b active, wal_status %', r.wal_status;
END $$;

-- 4. Streaming, and lag_bytes ~ 0 (shown as 0 B on the monitoring dashboard)
DO $$
DECLARE r record;
BEGIN
    SELECT application_name, state, client_addr,
           pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS lag_bytes
      INTO r FROM pg_stat_replication WHERE application_name = 'sub_replica_b';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'FAIL 4: sub_replica_b is not in pg_stat_replication';
    END IF;
    IF r.state <> 'streaming' THEN
        RAISE EXCEPTION 'FAIL 4: sub_replica_b state is % (expected streaming; catchup is normal during the first copy)', r.state;
    END IF;
    IF r.lag_bytes IS NULL THEN
        RAISE EXCEPTION 'FAIL 4: replay position of sub_replica_b is unknown (replay_lsn is NULL), so lag cannot be measured yet';
    END IF;
    IF r.lag_bytes > 1048576 THEN
        RAISE EXCEPTION 'FAIL 4: replica is % bytes behind (more than 1 MB)', r.lag_bytes;
    END IF;
    RAISE NOTICE 'PASS 4: sub_replica_b streaming from %, % bytes behind', r.client_addr, r.lag_bytes;
END $$;

SELECT application_name, state, client_addr,
       pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS lag_bytes, replay_lag
  FROM pg_stat_replication ORDER BY application_name;

-- Row counts: compare with verify_replica_b.sql on Windows 4 (they match once lag is 0 and no writes are in flight)
SELECT 'users' AS "table", count(*) AS primary_rows FROM users
UNION ALL SELECT 'branches', count(*) FROM branches
UNION ALL SELECT 'products', count(*) FROM products
UNION ALL SELECT 'branch_stock', count(*) FROM branch_stock
UNION ALL SELECT 'pickup_orders', count(*) FROM pickup_orders
UNION ALL SELECT 'order_items', count(*) FROM order_items
ORDER BY 1;

SELECT 'ALL 4 PRIMARY-SIDE CHECKS PASSED' AS result;

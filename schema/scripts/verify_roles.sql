-- ============================================================================
-- Least-Privilege Role Verification Suite - Option B (Gate 2 / Issue #22)
-- Owner: Michell (@man-rvg) - Windows 3 (Primary PostgreSQL 18 Administrator)
--
-- Verifies all 4 least-privilege roles (`coffee_app`, `coffee_readonly`,
-- `jc_monitor`, `replicator`) against `current_database()` inside a single
-- rolled-back transaction (modifies ZERO rows, works on empty or seeded DBs):
--   - Tests  1- 5 : Role attributes, pg_monitor, default_transaction_read_only, schema/DB grants
--   - Tests  6-11 : coffee_app (allowed writes/locks + denied DDL/DELETE/price UPDATE/alembic_version)
--   - Tests 12-16 : coffee_readonly (allowed reads + denied password_hash/user_sessions/alembic/writes)
--   - Tests 17-21 : jc_monitor (allowed monitoring/benchmarks + denied password_hash/email/sessions/writes)
--   - Tests 22-25 : replicator (allowed 6 published tables + denied user_sessions/alembic_version/writes)
--
-- Run as `postgres` (superuser) via `psql -v ON_ERROR_STOP=1 -f schema/scripts/verify_roles.sql`.
-- Also verify real per-role SCRAM-SHA-256 logins per `schema/README.md` Section 5.
-- ============================================================================

BEGIN;

DO $$
DECLARE
    role_rec record;
    target_role text;
    found_count integer;
    dummy_cnt bigint;
BEGIN
    -- ------------------------------------------------------------------------
    -- Tests 1-5: Cluster role attributes, role configs, and schema/DB grants
    -- ------------------------------------------------------------------------
    SELECT count(*)
    INTO found_count
    FROM pg_roles
    WHERE rolname IN ('coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator')
      AND rolcanlogin = true
      AND rolsuper = false
      AND rolcreatedb = false
      AND rolcreaterole = false;

    IF found_count <> 4 THEN
        RAISE EXCEPTION 'FAIL Test 1: expected 4 non-superuser login roles, found %', found_count;
    END IF;
    RAISE NOTICE 'PASS Test 1: all 4 roles exist with LOGIN and NOSUPERUSER/NOCREATEDB/NOCREATEROLE';

    SELECT count(*)
    INTO found_count
    FROM pg_roles
    WHERE (rolname = 'replicator' AND rolreplication = true)
       OR (rolname IN ('coffee_app', 'coffee_readonly', 'jc_monitor') AND rolreplication = false);

    IF found_count <> 4 THEN
        RAISE EXCEPTION 'FAIL Test 2: rolreplication must be true ONLY for replicator';
    END IF;
    RAISE NOTICE 'PASS Test 2: REPLICATION attribute granted ONLY to replicator';

    IF NOT pg_has_role('jc_monitor', 'pg_monitor', 'MEMBER')
       OR pg_has_role('coffee_app', 'pg_monitor', 'MEMBER')
       OR pg_has_role('coffee_readonly', 'pg_monitor', 'MEMBER')
       OR pg_has_role('replicator', 'pg_monitor', 'MEMBER') THEN
        RAISE EXCEPTION 'FAIL Test 3: pg_monitor membership must belong ONLY to jc_monitor';
    END IF;
    RAISE NOTICE 'PASS Test 3: pg_monitor granted ONLY to jc_monitor';

    FOR role_rec IN
        SELECT rolname, coalesce(rolconfig, ARRAY[]::text[]) AS cfg
        FROM pg_roles
        WHERE rolname IN ('coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator')
    LOOP
        IF role_rec.rolname IN ('coffee_readonly', 'jc_monitor') THEN
            IF NOT ('default_transaction_read_only=on' = ANY (role_rec.cfg)) THEN
                RAISE EXCEPTION 'FAIL Test 4: % is missing default_transaction_read_only=on', role_rec.rolname;
            END IF;
        ELSE
            IF 'default_transaction_read_only=on' = ANY (role_rec.cfg) THEN
                RAISE EXCEPTION 'FAIL Test 4: % should not force default_transaction_read_only=on', role_rec.rolname;
            END IF;
        END IF;
    END LOOP;
    RAISE NOTICE 'PASS Test 4: default_transaction_read_only=on configured on coffee_readonly & jc_monitor only';

    IF has_schema_privilege('public', 'public', 'CREATE') THEN
        RAISE EXCEPTION 'FAIL Test 5: PUBLIC still has CREATE on schema public';
    END IF;
    IF has_database_privilege('public', current_database(), 'CONNECT') THEN
        RAISE EXCEPTION 'FAIL Test 5: PUBLIC still has CONNECT on database %', current_database();
    END IF;
    FOREACH target_role IN ARRAY ARRAY['coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator']
    LOOP
        IF NOT has_database_privilege(target_role, current_database(), 'CONNECT')
           OR NOT has_schema_privilege(target_role, 'public', 'USAGE')
           OR has_schema_privilege(target_role, 'public', 'CREATE') THEN
            RAISE EXCEPTION 'FAIL Test 5: database/schema privileges misconfigured for %', target_role;
        END IF;
    END LOOP;
    RAISE NOTICE 'PASS Test 5: PUBLIC CONNECT/CREATE revoked; all 4 roles have CONNECT + USAGE (no CREATE)';

    -- ------------------------------------------------------------------------
    -- Tests 6-11: coffee_app (FastAPI Write pool)
    -- ------------------------------------------------------------------------
    IF NOT has_table_privilege('coffee_app', 'public.users', 'INSERT')
       OR has_table_privilege('coffee_app', 'public.users', 'DELETE')
       OR NOT has_table_privilege('coffee_app', 'public.user_sessions', 'INSERT')
       OR NOT has_table_privilege('coffee_app', 'public.user_sessions', 'DELETE')
       OR NOT has_table_privilege('coffee_app', 'public.pickup_orders', 'INSERT')
       OR NOT has_table_privilege('coffee_app', 'public.order_items', 'INSERT')
       OR has_table_privilege('coffee_app', 'public.order_items', 'UPDATE')
       OR has_table_privilege('coffee_app', 'public.order_items', 'DELETE')
       OR has_table_privilege('coffee_app', 'public.branch_stock', 'DELETE') THEN
        RAISE EXCEPTION 'FAIL Test 6: coffee_app write/delete privilege matrix mismatch';
    END IF;

    SET LOCAL ROLE coffee_app;

    PERFORM 1 FROM public.branches LIMIT 1;
    PERFORM 1 FROM public.products LIMIT 1;
    PERFORM 1 FROM public.users LIMIT 1;
    PERFORM 1 FROM public.user_sessions LIMIT 1;
    PERFORM 1 FROM public.pickup_orders LIMIT 1;
    PERFORM 1 FROM public.order_items LIMIT 1;
    PERFORM quantity FROM public.branch_stock LIMIT 1 FOR UPDATE;
    UPDATE public.branch_stock SET quantity = quantity WHERE false;
    DELETE FROM public.user_sessions WHERE false;
    RAISE NOTICE 'PASS Test 6: coffee_app allowed reads, FOR UPDATE/UPDATE branch_stock, INSERTs, and session logout DELETE';

    BEGIN
        DELETE FROM public.pickup_orders WHERE false;
        RAISE EXCEPTION 'FAIL Test 7: coffee_app DELETE on pickup_orders should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 7: coffee_app DELETE on pickup_orders denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        UPDATE public.pickup_orders SET total_cents = total_cents WHERE false;
        RAISE EXCEPTION 'FAIL Test 8: coffee_app UPDATE on pickup_orders should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 8: coffee_app UPDATE on pickup_orders denied (append-only receipts, SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        UPDATE public.products SET price_cents = price_cents WHERE false;
        RAISE EXCEPTION 'FAIL Test 9: coffee_app UPDATE on products should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 9: coffee_app UPDATE on products denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        EXECUTE 'CREATE TABLE public._coffee_app_should_fail (id int)';
        RAISE EXCEPTION 'FAIL Test 10: coffee_app CREATE TABLE should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 10: coffee_app CREATE TABLE in public denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM version_num FROM public.alembic_version LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 11: coffee_app SELECT on alembic_version should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 11: coffee_app SELECT on alembic_version denied (SQLSTATE %)', SQLSTATE;
    END;

    RESET ROLE;

    -- ------------------------------------------------------------------------
    -- Tests 12-16: coffee_readonly (FastAPI Gate 4 Read-Replica pool)
    -- ------------------------------------------------------------------------
    SET LOCAL ROLE coffee_readonly;

    PERFORM 1 FROM public.branches LIMIT 1;
    PERFORM 1 FROM public.products LIMIT 1;
    PERFORM 1 FROM public.branch_stock LIMIT 1;
    PERFORM 1 FROM public.pickup_orders LIMIT 1;
    PERFORM 1 FROM public.order_items LIMIT 1;
    PERFORM user_id, email, full_name, is_synthetic, created_at FROM public.users LIMIT 1;
    RAISE NOTICE 'PASS Test 12: coffee_readonly allowed SELECT on replicated tables and public user columns';

    BEGIN
        PERFORM password_hash FROM public.users LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 13: coffee_readonly users.password_hash should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 13: coffee_readonly users.password_hash denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM token_hash FROM public.user_sessions LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 14: coffee_readonly user_sessions should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 14: coffee_readonly user_sessions denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM version_num FROM public.alembic_version LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 15: coffee_readonly alembic_version should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 15: coffee_readonly alembic_version denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        UPDATE public.branch_stock SET quantity = quantity WHERE false;
        RAISE EXCEPTION 'FAIL Test 16a: coffee_readonly UPDATE branch_stock should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        NULL;
    END;
    BEGIN
        EXECUTE 'CREATE TABLE public._coffee_ro_should_fail (id int)';
        RAISE EXCEPTION 'FAIL Test 16b: coffee_readonly CREATE TABLE should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 16: coffee_readonly DML & DDL writes denied (SQLSTATE %)', SQLSTATE;
    END;

    RESET ROLE;

    -- ------------------------------------------------------------------------
    -- Tests 17-21: jc_monitor (JC Gate 3-4 benchmarks & monitoring)
    -- ------------------------------------------------------------------------
    SET LOCAL ROLE jc_monitor;

    PERFORM 1 FROM public.branches LIMIT 1;
    PERFORM 1 FROM public.products LIMIT 1;
    PERFORM 1 FROM public.branch_stock LIMIT 1;
    PERFORM 1 FROM public.pickup_orders LIMIT 1;
    PERFORM 1 FROM public.order_items LIMIT 1;
    PERFORM version_num FROM public.alembic_version LIMIT 1;
    SELECT count(*) INTO dummy_cnt FROM public.users;
    PERFORM user_id, is_synthetic, created_at FROM public.users LIMIT 1;
    SELECT count(*) INTO dummy_cnt FROM pg_stat_activity;
    RAISE NOTICE 'PASS Test 17: jc_monitor allowed benchmark reads, alembic_version, user count, and pg_stat_activity';

    BEGIN
        PERFORM password_hash FROM public.users LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 18: jc_monitor users.password_hash should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 18: jc_monitor users.password_hash denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM email FROM public.users LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 19: jc_monitor users.email should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 19: jc_monitor users.email denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM token_hash FROM public.user_sessions LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 20: jc_monitor user_sessions should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 20: jc_monitor user_sessions denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        UPDATE public.branch_stock SET quantity = quantity WHERE false;
        RAISE EXCEPTION 'FAIL Test 21a: jc_monitor UPDATE branch_stock should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        NULL;
    END;
    BEGIN
        EXECUTE 'CREATE TABLE public._jc_mon_should_fail (id int)';
        RAISE EXCEPTION 'FAIL Test 21b: jc_monitor CREATE TABLE should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 21: jc_monitor DML & DDL writes denied (SQLSTATE %)', SQLSTATE;
    END;

    RESET ROLE;

    -- ------------------------------------------------------------------------
    -- Tests 22-25: replicator (Gate 4 logical replication subscribers)
    -- ------------------------------------------------------------------------
    SET LOCAL ROLE replicator;

    PERFORM user_id, email, password_hash, full_name, is_synthetic, created_at FROM public.users LIMIT 1;
    PERFORM 1 FROM public.branches LIMIT 1;
    PERFORM 1 FROM public.products LIMIT 1;
    PERFORM 1 FROM public.branch_stock LIMIT 1;
    PERFORM 1 FROM public.pickup_orders LIMIT 1;
    PERFORM 1 FROM public.order_items LIMIT 1;
    RAISE NOTICE 'PASS Test 22: replicator allowed SELECT on all 6 published domain tables';

    BEGIN
        PERFORM token_hash FROM public.user_sessions LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 23: replicator user_sessions should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 23: replicator user_sessions denied (Primary-only table, SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM version_num FROM public.alembic_version LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 24: replicator alembic_version should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 24: replicator alembic_version denied (per-node DDL state, SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        UPDATE public.branch_stock SET quantity = quantity WHERE false;
        RAISE EXCEPTION 'FAIL Test 25a: replicator UPDATE branch_stock should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        NULL;
    END;
    BEGIN
        EXECUTE 'CREATE TABLE public._repl_should_fail (id int)';
        RAISE EXCEPTION 'FAIL Test 25b: replicator CREATE TABLE should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 25: replicator DML & DDL writes denied (SQLSTATE %)', SQLSTATE;
    END;

    RESET ROLE;

    RAISE NOTICE 'ALL 25 LEAST-PRIVILEGE ROLE VERIFICATION TESTS PASSED.';
END $$;

ROLLBACK;

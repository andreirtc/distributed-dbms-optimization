-- ============================================================================
-- Least-Privilege Role Verification Suite - Option B (Gate 2 / Issue #22)
-- Owner: Michell (@man-rvg) - Windows 3 (Primary PostgreSQL 18 Administrator)
--
-- Verifies least-privilege roles against `current_database()` inside a single
-- rolled-back transaction (modifies ZERO rows, works on empty or seeded DBs):
--   - Primary mode (`-v node=primary`, default): 26 tests across all 4 roles
--     (`coffee_app`, `coffee_readonly`, `jc_monitor`, `replicator`)
--   - Replica mode (`-v node=replica`): 15 tests verifying `coffee_readonly`
--     and `jc_monitor` read-only permissions AND confirming `coffee_app` /
--     `replicator` have zero CONNECT or write access on the subscriber DB
--   - Optional `-v migration_role=<role>`: also asserts CONNECT is preserved
--     for a dedicated non-owner `MIGRATION_DATABASE_URL` login
--
-- Prerequisites:
--   - SUPERUSER REQUIRED (`postgres` or local Homebrew superuser) via:
--     `psql -v ON_ERROR_STOP=1 -f schema/scripts/verify_roles.sql`
-- ============================================================================

\if :{?node}
\else
\set node primary
\endif

SELECT set_config('coffee.node', lower(trim(:'node')), false) AS _node_cfg \gset

\if :{?migration_role}
SELECT set_config('coffee.migration_role', trim(:'migration_role'), false) AS _mig_cfg \gset
\else
SELECT set_config('coffee.migration_role', '', false) AS _mig_cfg \gset
\endif

BEGIN;

DO $$
DECLARE
    v_node text := current_setting('coffee.node');
    v_mig  text := current_setting('coffee.migration_role');
    db_owner text;
    role_rec record;
    target_role text;
    tbl text;
    found_count integer;
    dummy_cnt bigint;
BEGIN
    IF NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
        RAISE EXCEPTION
            'Superuser required to run verify_roles.sql (current_user = "%").',
            current_user;
    END IF;

    IF v_node NOT IN ('primary', 'replica') THEN
        RAISE EXCEPTION 'Invalid -v node="%" (expected "primary" or "replica").', v_node;
    END IF;

    -- ------------------------------------------------------------------------
    -- Shared Checks 1-5: Role attributes, pg_monitor, defaults, schema/DB grants
    -- ------------------------------------------------------------------------
    IF v_node = 'primary' THEN
        SELECT count(*)
        INTO found_count
        FROM pg_roles
        WHERE rolname IN ('coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator')
          AND rolcanlogin = true
          AND rolsuper = false
          AND rolcreatedb = false
          AND rolcreaterole = false;

        IF found_count <> 4 THEN
            RAISE EXCEPTION 'FAIL Test 1: expected 4 non-superuser login roles on primary, found %', found_count;
        END IF;
        RAISE NOTICE 'PASS Test 1: all 4 primary roles exist with LOGIN and NOSUPERUSER/NOCREATEDB/NOCREATEROLE';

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
    ELSE
        SELECT count(*)
        INTO found_count
        FROM pg_roles
        WHERE rolname IN ('coffee_readonly', 'jc_monitor')
          AND rolcanlogin = true
          AND rolsuper = false
          AND rolcreatedb = false
          AND rolcreaterole = false
          AND rolreplication = false;

        IF found_count <> 2 THEN
            RAISE EXCEPTION 'FAIL Test 1: expected coffee_readonly & jc_monitor non-superuser roles on replica, found %', found_count;
        END IF;
        RAISE NOTICE 'PASS Test 1: coffee_readonly and jc_monitor exist with LOGIN and no elevated attributes';

        IF NOT pg_has_role('jc_monitor', 'pg_monitor', 'MEMBER')
           OR pg_has_role('coffee_readonly', 'pg_monitor', 'MEMBER') THEN
            RAISE EXCEPTION 'FAIL Test 2: pg_monitor membership must belong ONLY to jc_monitor on replica';
        END IF;
        RAISE NOTICE 'PASS Test 2: pg_monitor granted ONLY to jc_monitor';

        -- Replica safety check: coffee_app and replicator must have ZERO access on replica DB
        FOREACH target_role IN ARRAY ARRAY['coffee_app', 'replicator']
        LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = target_role) THEN
                IF has_database_privilege(target_role, current_database(), 'CONNECT')
                   OR has_schema_privilege(target_role, 'public', 'USAGE') THEN
                    RAISE EXCEPTION 'FAIL Test 3: % must NOT have CONNECT/USAGE on replica database %', target_role, current_database();
                END IF;
                FOREACH tbl IN ARRAY ARRAY[
                    'users', 'user_sessions', 'branches', 'products',
                    'branch_stock', 'pickup_orders', 'order_items', 'alembic_version'
                ]
                LOOP
                    IF has_table_privilege(target_role, format('public.%I', tbl), 'INSERT')
                       OR has_table_privilege(target_role, format('public.%I', tbl), 'UPDATE')
                       OR has_table_privilege(target_role, format('public.%I', tbl), 'DELETE') THEN
                        RAISE EXCEPTION 'FAIL Test 3: % has write privilege on public.% on replica', target_role, tbl;
                    END IF;
                END LOOP;
            END IF;
        END LOOP;
        RAISE NOTICE 'PASS Test 3: replica mode blocks coffee_app & replicator (zero CONNECT or write grants)';
    END IF;

    FOR role_rec IN
        SELECT rolname, coalesce(rolconfig, ARRAY[]::text[]) AS cfg
        FROM pg_roles
        WHERE rolname IN ('coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator')
    LOOP
        IF role_rec.rolname IN ('coffee_readonly', 'jc_monitor') THEN
            IF NOT ('default_transaction_read_only=on' = ANY (role_rec.cfg)) THEN
                RAISE EXCEPTION 'FAIL Test 4: % is missing default_transaction_read_only=on', role_rec.rolname;
            END IF;
        ELSIF v_node = 'primary' THEN
            IF 'default_transaction_read_only=on' = ANY (role_rec.cfg) THEN
                RAISE EXCEPTION 'FAIL Test 4: % should not force default_transaction_read_only=on', role_rec.rolname;
            END IF;
        END IF;
    END LOOP;
    RAISE NOTICE 'PASS Test 4: default_transaction_read_only=on configured on coffee_readonly & jc_monitor';

    IF has_schema_privilege('public', 'public', 'CREATE') THEN
        RAISE EXCEPTION 'FAIL Test 5: PUBLIC still has CREATE on schema public';
    END IF;
    IF has_database_privilege('public', current_database(), 'CONNECT') THEN
        RAISE EXCEPTION 'FAIL Test 5: PUBLIC still has CONNECT on database %', current_database();
    END IF;

    SELECT pg_get_userbyid(datdba) INTO db_owner FROM pg_database WHERE datname = current_database();
    IF NOT has_database_privilege(db_owner, current_database(), 'CONNECT') THEN
        RAISE EXCEPTION 'FAIL Test 5: database owner "%" lost CONNECT privilege', db_owner;
    END IF;
    IF v_mig <> '' AND NOT has_database_privilege(v_mig, current_database(), 'CONNECT') THEN
        RAISE EXCEPTION 'FAIL Test 5: migration_role "%" does not have CONNECT on %', v_mig, current_database();
    END IF;

    FOREACH target_role IN ARRAY (
        CASE WHEN v_node = 'primary'
             THEN ARRAY['coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator']
             ELSE ARRAY['coffee_readonly', 'jc_monitor']
        END
    )
    LOOP
        IF NOT has_database_privilege(target_role, current_database(), 'CONNECT')
           OR NOT has_schema_privilege(target_role, 'public', 'USAGE')
           OR has_schema_privilege(target_role, 'public', 'CREATE') THEN
            RAISE EXCEPTION 'FAIL Test 5: database/schema privileges misconfigured for %', target_role;
        END IF;
    END LOOP;
    RAISE NOTICE 'PASS Test 5: PUBLIC CONNECT/CREATE revoked; owner/migration_role & active roles have CONNECT + USAGE (no CREATE)';

    -- ------------------------------------------------------------------------
    -- Shared Read-Only Checks 6-10: coffee_readonly (Gate 4 Read-Replica pool)
    -- ------------------------------------------------------------------------
    SET LOCAL ROLE coffee_readonly;

    PERFORM 1 FROM public.branches LIMIT 1;
    PERFORM 1 FROM public.products LIMIT 1;
    PERFORM 1 FROM public.branch_stock LIMIT 1;
    PERFORM 1 FROM public.pickup_orders LIMIT 1;
    PERFORM 1 FROM public.order_items LIMIT 1;
    PERFORM user_id, email, full_name, is_synthetic, created_at FROM public.users LIMIT 1;
    RAISE NOTICE 'PASS Test 6: coffee_readonly allowed SELECT on replicated tables and public user columns';

    BEGIN
        PERFORM password_hash FROM public.users LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 7: coffee_readonly users.password_hash should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 7: coffee_readonly users.password_hash denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM token_hash FROM public.user_sessions LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 8: coffee_readonly user_sessions should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 8: coffee_readonly user_sessions denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM version_num FROM public.alembic_version LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 9: coffee_readonly alembic_version should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 9: coffee_readonly alembic_version denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        UPDATE public.branch_stock SET quantity = quantity WHERE false;
        RAISE EXCEPTION 'FAIL Test 10a: coffee_readonly UPDATE branch_stock should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        NULL;
    END;
    BEGIN
        EXECUTE 'CREATE TABLE public._coffee_ro_should_fail (id int)';
        RAISE EXCEPTION 'FAIL Test 10b: coffee_readonly CREATE TABLE should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 10: coffee_readonly DML & DDL writes denied (SQLSTATE %)', SQLSTATE;
    END;

    RESET ROLE;

    -- ------------------------------------------------------------------------
    -- Shared Monitoring Checks 11-15: jc_monitor (JC Gate 3-4 dashboard)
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
    RAISE NOTICE 'PASS Test 11: jc_monitor allowed benchmark reads, alembic_version, user count, and pg_stat_activity';

    BEGIN
        PERFORM password_hash FROM public.users LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 12: jc_monitor users.password_hash should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 12: jc_monitor users.password_hash denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM email FROM public.users LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 13: jc_monitor users.email should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 13: jc_monitor users.email denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM token_hash FROM public.user_sessions LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 14: jc_monitor user_sessions should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 14: jc_monitor user_sessions denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        UPDATE public.branch_stock SET quantity = quantity WHERE false;
        RAISE EXCEPTION 'FAIL Test 15a: jc_monitor UPDATE branch_stock should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        NULL;
    END;
    BEGIN
        EXECUTE 'CREATE TABLE public._jc_mon_should_fail (id int)';
        RAISE EXCEPTION 'FAIL Test 15b: jc_monitor CREATE TABLE should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 15: jc_monitor DML & DDL writes denied (SQLSTATE %)', SQLSTATE;
    END;

    RESET ROLE;

    IF v_node = 'replica' THEN
        RAISE NOTICE 'ALL 15 REPLICA LEAST-PRIVILEGE ROLE VERIFICATION TESTS PASSED.';
        RETURN;
    END IF;

    -- ------------------------------------------------------------------------
    -- Primary-Only Checks 16-22: coffee_app (FastAPI Write pool, Option A)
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
        RAISE EXCEPTION 'FAIL Test 16: coffee_app write/delete privilege matrix mismatch';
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
    RAISE NOTICE 'PASS Test 16: coffee_app allowed reads, FOR UPDATE + UPDATE(quantity) on branch_stock, INSERTs, and session logout DELETE';

    BEGIN
        UPDATE public.branch_stock SET branch_code = branch_code WHERE false;
        RAISE EXCEPTION 'FAIL Test 17a: coffee_app UPDATE on branch_stock.branch_code should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        NULL;
    END;
    BEGIN
        UPDATE public.branch_stock SET product_slug = product_slug WHERE false;
        RAISE EXCEPTION 'FAIL Test 17b: coffee_app UPDATE on branch_stock.product_slug should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 17: coffee_app UPDATE on branch_stock key columns denied (only quantity allowed, SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        DELETE FROM public.pickup_orders WHERE false;
        RAISE EXCEPTION 'FAIL Test 18: coffee_app DELETE on pickup_orders should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 18: coffee_app DELETE on pickup_orders denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        UPDATE public.pickup_orders SET total_cents = total_cents WHERE false;
        RAISE EXCEPTION 'FAIL Test 19: coffee_app UPDATE on pickup_orders should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 19: coffee_app UPDATE on pickup_orders denied (Option A append-only receipts, SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        UPDATE public.products SET price_cents = price_cents WHERE false;
        RAISE EXCEPTION 'FAIL Test 20: coffee_app UPDATE on products should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 20: coffee_app UPDATE on products denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        EXECUTE 'CREATE TABLE public._coffee_app_should_fail (id int)';
        RAISE EXCEPTION 'FAIL Test 21: coffee_app CREATE TABLE should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 21: coffee_app CREATE TABLE in public denied (SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM version_num FROM public.alembic_version LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 22: coffee_app SELECT on alembic_version should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 22: coffee_app SELECT on alembic_version denied (SQLSTATE %)', SQLSTATE;
    END;

    RESET ROLE;

    -- ------------------------------------------------------------------------
    -- Primary-Only Checks 23-26: replicator (Gate 4 logical replication)
    -- ------------------------------------------------------------------------
    SET LOCAL ROLE replicator;

    PERFORM user_id, email, password_hash, full_name, is_synthetic, created_at FROM public.users LIMIT 1;
    PERFORM 1 FROM public.branches LIMIT 1;
    PERFORM 1 FROM public.products LIMIT 1;
    PERFORM 1 FROM public.branch_stock LIMIT 1;
    PERFORM 1 FROM public.pickup_orders LIMIT 1;
    PERFORM 1 FROM public.order_items LIMIT 1;
    RAISE NOTICE 'PASS Test 23: replicator allowed SELECT on all 6 published domain tables';

    BEGIN
        PERFORM token_hash FROM public.user_sessions LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 24: replicator user_sessions should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 24: replicator user_sessions denied (Primary-only table, SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        PERFORM version_num FROM public.alembic_version LIMIT 1;
        RAISE EXCEPTION 'FAIL Test 25: replicator alembic_version should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 25: replicator alembic_version denied (per-node DDL state, SQLSTATE %)', SQLSTATE;
    END;

    BEGIN
        UPDATE public.branch_stock SET quantity = quantity WHERE false;
        RAISE EXCEPTION 'FAIL Test 26a: replicator UPDATE branch_stock should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        NULL;
    END;
    BEGIN
        EXECUTE 'CREATE TABLE public._repl_should_fail (id int)';
        RAISE EXCEPTION 'FAIL Test 26b: replicator CREATE TABLE should be denied';
    EXCEPTION WHEN insufficient_privilege THEN
        RAISE NOTICE 'PASS Test 26: replicator DML & DDL writes denied (SQLSTATE %)', SQLSTATE;
    END;

    RESET ROLE;

    RAISE NOTICE 'ALL 26 PRIMARY LEAST-PRIVILEGE ROLE VERIFICATION TESTS PASSED.';
END $$;

ROLLBACK;

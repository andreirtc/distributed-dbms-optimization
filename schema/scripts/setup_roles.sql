-- ============================================================================
-- Least-Privilege PostgreSQL 18 Role & Grant Setup - Option B (Gate 2 / Issue #22)
-- Owner: Michell (@man-rvg) - Windows 3 (Primary PostgreSQL 18 Administrator)
--
-- Creates/updates least-privilege roles idempotently with ZERO passwords in SQL
-- or command-line arguments:
--   Primary (-v node=primary, default):
--     1. coffee_app      : FastAPI Write pool (DATABASE_URL / Gate 4 :5433)
--     2. coffee_readonly : FastAPI Read-Replica pool (Gate 4 :5434)
--     3. jc_monitor      : JC's benchmarks & monitoring dashboard (Windows 2)
--     4. replicator      : Gate 4 logical replication subscribers (Replica A & B)
--   Replica (-v node=replica, for Replica A & Replica B in Gate 4):
--     - Configures ONLY coffee_readonly and jc_monitor.
--     - Explicitly revokes coffee_app & replicator access on current_database()
--       so a misrouted write URL cannot write to a subscriber and break replication.
--
-- Prerequisites:
--   - SUPERUSER REQUIRED (`postgres` on Windows/Linux, or local Homebrew superuser
--     on macOS) because this script runs CREATE ROLE, grants REPLICATION and
--     pg_monitor membership, and reads pg_authid for password_set status.
--   - Target database migrated to Option B (`alembic -c schema/alembic.ini upgrade head`, or `20261207_0001` for the Act 2 baseline).
--
-- Optional psql variables:
--   -v node=primary|replica         Target node role (defaults to primary)
--   -v migration_role=<role_name>   Preserve CONNECT for a separate non-owner
--                                   MIGRATION_DATABASE_URL login role
--
-- Password handling (NEVER put passwords in SQL, Git, or psql -v argv):
--   - After running this script, set each role password interactively inside psql
--     using `\password <role>`, which hashes the password client-side with
--     SCRAM-SHA-256 before sending it to the server (preventing plaintext leaks
--     in process arguments and `log_statement = 'ddl'` server logs).
--   - Re-running this script preserves existing cluster-wide passwords cleanly.
-- ============================================================================

\if :{?node}
\else
\set node primary
\endif

SELECT
    set_config('coffee.node', lower(trim(:'node')), false) AS _node_cfg,
    (lower(trim(:'node')) = 'primary') AS _is_primary,
    (lower(trim(:'node')) = 'replica') AS _is_replica
\gset

\if :{?migration_role}
SELECT set_config('coffee.migration_role', trim(:'migration_role'), false) AS _mig_cfg \gset
\else
SELECT set_config('coffee.migration_role', '', false) AS _mig_cfg \gset
\endif

BEGIN;

-- 1. Pre-flight checks: superuser, valid node mode, optional migration_role, Option B tables
DO $$
DECLARE
    v_node text := current_setting('coffee.node');
    v_mig  text := current_setting('coffee.migration_role');
    missing_tables text[];
BEGIN
    IF NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
        RAISE EXCEPTION
            'Superuser required to run setup_roles.sql (current_user = "%"). Connect as postgres or your local PostgreSQL superuser.',
            current_user;
    END IF;

    IF v_node NOT IN ('primary', 'replica') THEN
        RAISE EXCEPTION
            'Invalid -v node="%" (expected "primary" or "replica").',
            v_node;
    END IF;

    IF v_mig <> '' THEN
        IF lower(v_mig) = 'public' OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_mig) THEN
            RAISE EXCEPTION
                'Migration role "%" does not exist (or is invalid). Create it first or omit -v migration_role.',
                v_mig;
        END IF;
    END IF;

    SELECT array_agg(t)
    INTO missing_tables
    FROM unnest(ARRAY[
        'users',
        'user_sessions',
        'branches',
        'products',
        'branch_stock',
        'pickup_orders',
        'order_items',
        'alembic_version'
    ]) AS t
    WHERE to_regclass(format('public.%I', t)) IS NULL;

    IF missing_tables IS NOT NULL THEN
        RAISE EXCEPTION
            'Option B tables missing in database "%" (%). Run `alembic -c schema/alembic.ini upgrade head` (or `20261207_0001` for the Act 2 baseline) first.',
            current_database(),
            array_to_string(missing_tables, ', ');
    END IF;

    IF current_setting('password_encryption') <> 'scram-sha-256' THEN
        RAISE WARNING
            'password_encryption is "%" (expected "scram-sha-256" on PostgreSQL 18).',
            current_setting('password_encryption');
    END IF;
END $$;

-- 2. Create cluster-wide login roles idempotently (fail-closed: set passwords via \password)
SELECT 'CREATE ROLE coffee_readonly LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coffee_readonly')\gexec

SELECT 'CREATE ROLE jc_monitor LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'jc_monitor')\gexec

\if :_is_primary
SELECT 'CREATE ROLE coffee_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coffee_app')\gexec

SELECT 'CREATE ROLE replicator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE REPLICATION'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'replicator')\gexec
\endif

-- 3. Enforce exact role attributes & session read-only defaults
--    Note: default_transaction_read_only is a convenience default (sessions can override
--    it with SET); real read-only enforcement comes from having ZERO write GRANTs below.
ALTER ROLE coffee_readonly WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE coffee_readonly SET default_transaction_read_only = on;

ALTER ROLE jc_monitor      WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE jc_monitor      SET default_transaction_read_only = on;

\if :_is_primary
ALTER ROLE coffee_app      WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE coffee_app      RESET default_transaction_read_only;

ALTER ROLE replicator      WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE REPLICATION;
ALTER ROLE replicator      RESET default_transaction_read_only;
\endif

-- 4. Built-in monitoring membership: ONLY jc_monitor receives pg_monitor
SELECT format('REVOKE pg_monitor FROM %I', rolname)
FROM pg_roles
WHERE rolname IN ('coffee_app', 'coffee_readonly', 'replicator')
  AND pg_has_role(rolname, 'pg_monitor', 'MEMBER')\gexec

SELECT 'GRANT pg_monitor TO jc_monitor'
WHERE NOT pg_has_role('jc_monitor', 'pg_monitor', 'MEMBER')\gexec

-- 5. Database & schema lockdown (scoped dynamically to current_database())
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database())\gexec

-- Reset database, schema, and Option B table grants for any existing project roles
-- (leaves extensions such as Gate 3 pg_stat_statements untouched!)
SELECT format('REVOKE ALL ON DATABASE %I FROM %I', current_database(), rolname)
FROM pg_roles
WHERE rolname IN ('coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator')\gexec

REVOKE ALL ON SCHEMA public FROM PUBLIC;

SELECT format('REVOKE ALL ON SCHEMA public FROM %I', rolname)
FROM pg_roles
WHERE rolname IN ('coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator')\gexec

REVOKE ALL ON TABLE
    public.users,
    public.user_sessions,
    public.branches,
    public.products,
    public.branch_stock,
    public.pickup_orders,
    public.order_items,
    public.alembic_version
FROM PUBLIC;

SELECT format(
    'REVOKE ALL ON TABLE public.users, public.user_sessions, public.branches, public.products, public.branch_stock, public.pickup_orders, public.order_items, public.alembic_version FROM %I',
    rolname
)
FROM pg_roles
WHERE rolname IN ('coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator')\gexec

-- Always preserve CONNECT + schema USAGE for the database owner (even if non-superuser)
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', d.datname, pg_get_userbyid(d.datdba))
FROM pg_database AS d
WHERE d.datname = current_database()\gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', pg_get_userbyid(d.datdba))
FROM pg_database AS d
WHERE d.datname = current_database()\gexec

-- Preserve CONNECT + schema USAGE for an optional dedicated MIGRATION_DATABASE_URL login role
SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), current_setting('coffee.migration_role'))
WHERE current_setting('coffee.migration_role') <> ''\gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', current_setting('coffee.migration_role'))
WHERE current_setting('coffee.migration_role') <> ''\gexec

-- 6. Grants applied on BOTH Primary and Replica nodes (coffee_readonly + jc_monitor)
SELECT format('GRANT CONNECT ON DATABASE %I TO coffee_readonly, jc_monitor', current_database())\gexec
GRANT USAGE ON SCHEMA public TO coffee_readonly, jc_monitor;

-- 6a. coffee_readonly: FastAPI Gate 4 Read-Replica pool (NO writes, NO password_hash, NO user_sessions)
GRANT SELECT ON TABLE
    public.branches,
    public.products,
    public.branch_stock,
    public.pickup_orders,
    public.order_items
TO coffee_readonly;
GRANT SELECT (user_id, email, full_name, is_synthetic, created_at)
    ON TABLE public.users TO coffee_readonly;

-- 6b. jc_monitor: JC Gate 3-4 benchmarks & dashboard (NO writes, NO password_hash/email, NO user_sessions)
GRANT SELECT ON TABLE
    public.branches,
    public.products,
    public.branch_stock,
    public.pickup_orders,
    public.order_items,
    public.alembic_version
TO jc_monitor;
GRANT SELECT (user_id, is_synthetic, created_at)
    ON TABLE public.users TO jc_monitor;

-- 7. Primary-only grants (SKIPPED on -v node=replica so subscribers stay strictly write-free!)
\if :_is_primary
SELECT format('GRANT CONNECT ON DATABASE %I TO coffee_app, replicator', current_database())\gexec
GRANT USAGE ON SCHEMA public TO coffee_app, replicator;

-- 7a. coffee_app: FastAPI Write pool
--     - Column-level UPDATE (quantity) on branch_stock allows SELECT ... FOR UPDATE + stock debit
--       while preventing PK changes to branch_code or product_slug.
--     - Option A: pickup_orders & order_items are append-only (SELECT, INSERT only; compute
--       total_cents server-side before INSERT so saved receipts are never updated).
GRANT SELECT ON TABLE public.branches, public.products TO coffee_app;
GRANT SELECT, UPDATE (quantity) ON TABLE public.branch_stock TO coffee_app;
GRANT SELECT, INSERT ON TABLE public.users TO coffee_app;
GRANT SELECT, INSERT, DELETE ON TABLE public.user_sessions TO coffee_app;
GRANT SELECT, INSERT ON TABLE public.pickup_orders, public.order_items TO coffee_app;

-- 7b. replicator: Gate 4 logical replication initial table-sync COPY on the 6 published tables ONLY
--     Explicitly excludes public.user_sessions (Primary-only) and public.alembic_version (per-node DDL)
GRANT SELECT ON TABLE
    public.users,
    public.branches,
    public.products,
    public.branch_stock,
    public.pickup_orders,
    public.order_items
TO replicator;
\endif

COMMIT;

-- 8. Summary audit output (never prints passwords)
SELECT
    current_setting('coffee.node') AS node_mode,
    r.rolname AS role_name,
    has_database_privilege(r.rolname, current_database(), 'CONNECT') AS can_connect_db,
    r.rolsuper AS is_superuser,
    r.rolreplication AS has_replication,
    pg_has_role(r.rolname, 'pg_monitor', 'MEMBER') AS has_pg_monitor,
    (a.rolpassword IS NOT NULL) AS password_set,
    coalesce(array_to_string(r.rolconfig, ', '), '(default)') AS role_config
FROM pg_roles AS r
JOIN pg_authid AS a ON a.oid = r.oid
WHERE r.rolname IN ('coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator')
ORDER BY r.rolname;

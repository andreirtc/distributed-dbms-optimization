-- ============================================================================
-- Least-Privilege PostgreSQL 18 Role & Grant Setup - Option B (Gate 2 / Issue #22)
-- Owner: Michell (@man-rvg) - Windows 3 (Primary PostgreSQL 18 Administrator)
--
-- Creates/updates all 4 project roles idempotently with ZERO hardcoded passwords:
--   1. coffee_app      : FastAPI Write pool (DATABASE_URL / Gate 4 WRITE_DATABASE_URL)
--   2. coffee_readonly : FastAPI Read-Replica pool (Gate 4 READ_DATABASE_URL)
--   3. jc_monitor      : JC's benchmarks & live monitoring dashboard (Windows 2)
--   4. replicator      : Gate 4 logical replication subscribers (Replica A & B)
--
-- Prerequisites:
--   - Target database migrated to Option B head (`alembic -c schema/alembic.ini upgrade head`).
--   - Run as `postgres` (or another superuser/database owner) via `psql -v ON_ERROR_STOP=1`.
--
-- Password handling (NEVER commit real passwords to Git):
--   - First-time setup: pass masked runtime psql variables `-v app_pw=... -v ro_pw=...
--     -v mon_pw=... -v repl_pw=...` (see `schema/README.md` Section 5).
--   - Re-applying grants (e.g. after recreating a local dev DB): omit `-v *_pw` flags;
--     existing cluster-wide passwords are preserved and per-database grants are re-applied.
-- ============================================================================

BEGIN;

-- 1. Pre-flight check: verify Option B tables + alembic_version exist before granting
DO $$
DECLARE
    missing_tables text[];
BEGIN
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
            'Option B tables missing in database "%" (%). Run `alembic -c schema/alembic.ini upgrade head` first.',
            current_database(),
            array_to_string(missing_tables, ', ');
    END IF;

    IF current_setting('password_encryption') <> 'scram-sha-256' THEN
        RAISE WARNING
            'password_encryption is "%" (expected "scram-sha-256" on PostgreSQL 18).',
            current_setting('password_encryption');
    END IF;
END $$;

-- 2. Create all 4 cluster-wide login roles idempotently (fail-closed: no password yet unless supplied)
SELECT 'CREATE ROLE coffee_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coffee_app')\gexec

SELECT 'CREATE ROLE coffee_readonly LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'coffee_readonly')\gexec

SELECT 'CREATE ROLE jc_monitor LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'jc_monitor')\gexec

SELECT 'CREATE ROLE replicator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE REPLICATION'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'replicator')\gexec

-- 3. Enforce exact role attributes & session-level read-only defaults
ALTER ROLE coffee_app      WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE coffee_app      RESET default_transaction_read_only;

ALTER ROLE coffee_readonly WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE coffee_readonly SET default_transaction_read_only = on;

ALTER ROLE jc_monitor      WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
ALTER ROLE jc_monitor      SET default_transaction_read_only = on;

ALTER ROLE replicator      WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE REPLICATION;
ALTER ROLE replicator      RESET default_transaction_read_only;

-- 4. Optional password updates from runtime psql variables (reject blank/whitespace values)
\if :{?app_pw}
SELECT set_config('coffee.pw_empty', (length(trim(:'app_pw')) = 0)::text, false) AS _ok \gset
DO $$
BEGIN
    IF current_setting('coffee.pw_empty') = 'true' THEN
        RAISE EXCEPTION 'Refusing empty or whitespace-only password for coffee_app.';
    END IF;
END $$;
ALTER ROLE coffee_app WITH PASSWORD :'app_pw';
\endif

\if :{?ro_pw}
SELECT set_config('coffee.pw_empty', (length(trim(:'ro_pw')) = 0)::text, false) AS _ok \gset
DO $$
BEGIN
    IF current_setting('coffee.pw_empty') = 'true' THEN
        RAISE EXCEPTION 'Refusing empty or whitespace-only password for coffee_readonly.';
    END IF;
END $$;
ALTER ROLE coffee_readonly WITH PASSWORD :'ro_pw';
\endif

\if :{?mon_pw}
SELECT set_config('coffee.pw_empty', (length(trim(:'mon_pw')) = 0)::text, false) AS _ok \gset
DO $$
BEGIN
    IF current_setting('coffee.pw_empty') = 'true' THEN
        RAISE EXCEPTION 'Refusing empty or whitespace-only password for jc_monitor.';
    END IF;
END $$;
ALTER ROLE jc_monitor WITH PASSWORD :'mon_pw';
\endif

\if :{?repl_pw}
SELECT set_config('coffee.pw_empty', (length(trim(:'repl_pw')) = 0)::text, false) AS _ok \gset
DO $$
BEGIN
    IF current_setting('coffee.pw_empty') = 'true' THEN
        RAISE EXCEPTION 'Refusing empty or whitespace-only password for replicator.';
    END IF;
END $$;
ALTER ROLE replicator WITH PASSWORD :'repl_pw';
\endif

-- 5. Built-in monitoring membership: ONLY jc_monitor receives pg_monitor
SELECT format('REVOKE pg_monitor FROM %I', rolname)
FROM pg_roles
WHERE rolname IN ('coffee_app', 'coffee_readonly', 'replicator')
  AND pg_has_role(rolname, 'pg_monitor', 'MEMBER')\gexec
SELECT 'GRANT pg_monitor TO jc_monitor'
WHERE NOT pg_has_role('jc_monitor', 'pg_monitor', 'MEMBER')\gexec

-- 6. Database & schema lockdown (scoped dynamically to current_database())
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database())\gexec
SELECT format(
    'GRANT CONNECT ON DATABASE %I TO coffee_app, coffee_readonly, jc_monitor, replicator',
    current_database()
)\gexec

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM coffee_app, coffee_readonly, jc_monitor, replicator;
GRANT USAGE ON SCHEMA public TO coffee_app, coffee_readonly, jc_monitor, replicator;

-- Reset grants on our 8 Option B tables only (leaves extensions like pg_stat_statements intact!)
REVOKE ALL ON TABLE
    public.users,
    public.user_sessions,
    public.branches,
    public.products,
    public.branch_stock,
    public.pickup_orders,
    public.order_items,
    public.alembic_version
FROM PUBLIC, coffee_app, coffee_readonly, jc_monitor, replicator;

-- 7. Per-role least-privilege table & column grants
-- 7a. coffee_app: FastAPI Write pool (append-only receipts, FOR UPDATE stock debit, auth/sessions)
GRANT SELECT ON TABLE public.branches, public.products TO coffee_app;
GRANT SELECT, UPDATE ON TABLE public.branch_stock TO coffee_app;
GRANT SELECT, INSERT ON TABLE public.users TO coffee_app;
GRANT SELECT, INSERT, DELETE ON TABLE public.user_sessions TO coffee_app;
GRANT SELECT, INSERT ON TABLE public.pickup_orders, public.order_items TO coffee_app;

-- 7b. coffee_readonly: FastAPI Gate 4 Read-Replica pool (NO writes, NO password_hash, NO user_sessions)
GRANT SELECT ON TABLE
    public.branches,
    public.products,
    public.branch_stock,
    public.pickup_orders,
    public.order_items
TO coffee_readonly;
GRANT SELECT (user_id, email, full_name, is_synthetic, created_at)
    ON TABLE public.users TO coffee_readonly;

-- 7c. jc_monitor: JC Gate 3-4 benchmarks & dashboard (NO writes, NO password_hash/email, NO user_sessions)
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

-- 7d. replicator: Gate 4 logical replication initial table-sync COPY on the 6 published tables ONLY
--     Explicitly excludes public.user_sessions (Primary-only) and public.alembic_version (per-node DDL)
GRANT SELECT ON TABLE
    public.users,
    public.branches,
    public.products,
    public.branch_stock,
    public.pickup_orders,
    public.order_items
TO replicator;

COMMIT;

-- 8. Summary audit output (never prints passwords)
SELECT
    r.rolname AS role_name,
    r.rolcanlogin AS can_login,
    r.rolsuper AS is_superuser,
    r.rolreplication AS has_replication,
    pg_has_role(r.rolname, 'pg_monitor', 'MEMBER') AS has_pg_monitor,
    (a.rolpassword IS NOT NULL) AS password_set,
    coalesce(array_to_string(r.rolconfig, ', '), '(default)') AS role_config
FROM pg_roles AS r
JOIN pg_authid AS a ON a.oid = r.oid
WHERE r.rolname IN ('coffee_app', 'coffee_readonly', 'jc_monitor', 'replicator')
ORDER BY r.rolname;

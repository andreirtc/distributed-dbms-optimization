-- ============================================================================
-- coffee_db fingerprint (Rei, Gate 3 step 6 / Gate 5 step 3)
--
-- Read-only. Prints one line per fact as  kind|object|value  so two databases can be compared line by line:
--   psql -h 127.0.0.1 -U postgres -d coffee_db -X -At -F "|" -f infra\backup\coffee_db_fingerprint.sql
--
-- What it prints for every table in schema public:
--   rows        exact row count
--   content     an order-independent hash of every column of every row (sum of per-row md5 prefixes),
--               so a changed value, a missing row or an extra row changes it
--   indexes     md5 of all index definitions on the table (catches a missing Gate 3 index)
--   constraints md5 of all PK / FK / UNIQUE / CHECK definitions (catches a missing constraint)
-- plus the alembic revision and every sequence's last value.
--
-- Everything runs in one REPEATABLE READ READ ONLY transaction, so all lines describe the same moment.
-- TimeZone and DateStyle are pinned so the same data gives the same text on any laptop.
-- ============================================================================
\set ON_ERROR_STOP on
SET TimeZone = 'UTC';
SET DateStyle = 'ISO, YMD';
SET IntervalStyle = 'postgres';
SET extra_float_digits = 3;
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;

WITH tbl AS (
    SELECT c.oid, c.relname
    FROM pg_class c
    WHERE c.relnamespace = 'public'::regnamespace
      AND c.relkind IN ('r', 'p')
),
facts AS (
    SELECT 'rows' AS kind, relname AS object,
           (xpath('/row/v/text()',
                  query_to_xml(format('SELECT count(*) AS v FROM public.%I', relname), false, true, '')))[1]::text AS value
    FROM tbl
    UNION ALL
    SELECT 'content', relname,
           (xpath('/row/v/text()',
                  query_to_xml(format(
                      'SELECT coalesce(sum((''x'' || substr(md5(t::text), 1, 15))::bit(60)::bigint::numeric), 0) AS v FROM public.%I AS t',
                      relname), false, true, '')))[1]::text
    FROM tbl
    UNION ALL
    SELECT 'indexes', t.relname,
           count(i.indexrelid)::text || ':' || md5(coalesce(string_agg(pg_get_indexdef(i.indexrelid), ';' ORDER BY pg_get_indexdef(i.indexrelid)), ''))
    FROM tbl t
    LEFT JOIN pg_index i ON i.indrelid = t.oid
    GROUP BY t.relname
    UNION ALL
    SELECT 'constraints', t.relname,
           count(k.oid)::text || ':' || md5(coalesce(string_agg(k.conname || ' ' || pg_get_constraintdef(k.oid), ';' ORDER BY k.conname), ''))
    FROM tbl t
    LEFT JOIN pg_constraint k ON k.conrelid = t.oid
    GROUP BY t.relname
    UNION ALL
    SELECT 'sequence', sequencename, coalesce(last_value::text, 'unused')
    FROM pg_sequences
    WHERE schemaname = 'public'
    UNION ALL
    SELECT 'alembic', 'version_num',
           CASE WHEN to_regclass('public.alembic_version') IS NULL THEN 'missing'
                ELSE (xpath('/row/v/text()',
                            query_to_xml('SELECT string_agg(version_num, '','') AS v FROM public.alembic_version', false, true, '')))[1]::text
           END
)
SELECT kind, object, value
FROM facts
ORDER BY kind, object;

COMMIT;

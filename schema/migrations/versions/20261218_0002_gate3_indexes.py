"""Gate 3 Composite B-Tree Indexes for Benchmark Optimization (Issue #22 / Issue #36)

Revision ID: 20261218_0002
Revises: 20261207_0001
Create Date: 2026-12-18 15:35:00+00:00

Adds the 3 reviewed Gate 3 composite/secondary B-Tree indexes + ANALYZE so
Primary (Windows 3), Replica A (MacBook M2), and Replica B (Windows 4) stay
schema-identical during Act 3 optimization and Gate 4 logical replication:

  1. idx_pickup_orders_branch_created
       ON pickup_orders (branch_code, created_at DESC)
       -> Accelerates Scenario 2 (branch pickup queue / 30-day lookup)
  2. idx_pickup_orders_user_created_id
       ON pickup_orders (user_id, created_at DESC, order_id DESC)
       WHERE user_id IS NOT NULL
       -> Partial composite index accelerating Scenarios 1a/1b
          (GET /api/v1/me/orders keyset cursor pagination) while excluding
          NULL guest orders from the B-Tree
  3. idx_order_items_product_slug
       ON order_items (product_slug)
       -> Primarily supports the order_items -> products ON DELETE RESTRICT
          foreign-key check and selective product lookups (note: on 500k warm
          runs Scenario 4 aggregation measured ~0.79x due to heap-fetch /
          selectivity tradeoffs and is reported honestly alongside Scenarios 1-2)

Notes:
  - Keep `coffee_db` at revision `20261207_0001` (`alembic upgrade 20261207_0001`)
    while capturing unindexed Act 2 baselines; upgrade to `20261218_0002` (`head`)
    for Act 3 and Gate 4 (run separately on Primary, Replica A, and Replica B
    because PostgreSQL logical replication does not replicate DDL or indexes).
  - Pause application writes briefly while applying on a large table: `CREATE INDEX`
    inside Alembic's transaction takes a brief write lock (~2s at 500k orders),
    guarded by `SET LOCAL lock_timeout = '5s'`.
  - Uses `IF NOT EXISTS` paired with an explicit `pg_get_indexdef()` + `indisvalid`
    / `indisready` verification block so pre-existing exact Act 3 indexes succeed
    cleanly while any invalid or mismatched index under the same name fails fast
    and rolls back.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261218_0002"
down_revision: Union[str, Sequence[str], None] = "20261207_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the 3 Gate 3 B-Tree indexes, verify exact definitions, and ANALYZE."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_pickup_orders_branch_created "
        "ON pickup_orders (branch_code, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_pickup_orders_user_created_id "
        "ON pickup_orders (user_id, created_at DESC, order_id DESC) "
        "WHERE user_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_order_items_product_slug "
        "ON order_items (product_slug)"
    )
    op.execute(
        """
        DO $$
        DECLARE
            rec record;
            tbl_schema text;
            expected_def text;
            actual_def text;
            is_valid boolean;
            is_ready boolean;
        BEGIN
            FOR rec IN
                SELECT *
                FROM (VALUES
                    (
                        'pickup_orders'::regclass,
                        'idx_pickup_orders_branch_created',
                        'CREATE INDEX idx_pickup_orders_branch_created ON %I.pickup_orders USING btree (branch_code, created_at DESC)'
                    ),
                    (
                        'pickup_orders'::regclass,
                        'idx_pickup_orders_user_created_id',
                        'CREATE INDEX idx_pickup_orders_user_created_id ON %I.pickup_orders USING btree (user_id, created_at DESC, order_id DESC) WHERE (user_id IS NOT NULL)'
                    ),
                    (
                        'order_items'::regclass,
                        'idx_order_items_product_slug',
                        'CREATE INDEX idx_order_items_product_slug ON %I.order_items USING btree (product_slug)'
                    )
                ) AS expected(tbl_oid, idx_name, def_template)
            LOOP
                SELECT n.nspname
                INTO tbl_schema
                FROM pg_class AS t
                JOIN pg_namespace AS n ON n.oid = t.relnamespace
                WHERE t.oid = rec.tbl_oid;

                expected_def := format(rec.def_template, tbl_schema);

                SELECT pg_get_indexdef(i.indexrelid), i.indisvalid, i.indisready
                INTO actual_def, is_valid, is_ready
                FROM pg_index AS i
                JOIN pg_class AS c ON c.oid = i.indexrelid
                JOIN pg_namespace AS n ON n.oid = c.relnamespace
                WHERE n.nspname = tbl_schema
                  AND c.relname = rec.idx_name;

                IF actual_def IS NULL THEN
                    RAISE EXCEPTION 'Expected Gate 3 index "%.%" was not found after CREATE INDEX.',
                        tbl_schema, rec.idx_name;
                END IF;
                IF NOT (is_valid AND is_ready) THEN
                    RAISE EXCEPTION 'Gate 3 index "%.%" is invalid or not ready (indisvalid=%, indisready=%). Drop it and re-run alembic upgrade head.',
                        tbl_schema, rec.idx_name, is_valid, is_ready;
                END IF;
                IF actual_def <> expected_def THEN
                    RAISE EXCEPTION 'Gate 3 index "%.%" definition mismatch. Actual: [%] | Expected: [%]. Drop the mismatched index and re-run alembic upgrade head.',
                        tbl_schema, rec.idx_name, actual_def, expected_def;
                END IF;
            END LOOP;
        END $$
        """
    )
    op.execute("ANALYZE pickup_orders, order_items")


def downgrade() -> None:
    """Drop the 3 Gate 3 B-Tree indexes in reverse order (preserves all table rows)."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP INDEX IF EXISTS idx_order_items_product_slug")
    op.execute("DROP INDEX IF EXISTS idx_pickup_orders_user_created_id")
    op.execute("DROP INDEX IF EXISTS idx_pickup_orders_branch_created")
    op.execute("ANALYZE pickup_orders, order_items")

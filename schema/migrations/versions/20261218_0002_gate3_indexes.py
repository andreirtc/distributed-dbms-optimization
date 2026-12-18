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
       -> Accelerates Scenario 4 (product-level analytics) and supports
          the order_items -> products ON DELETE RESTRICT foreign-key check

Notes:
  - Keep `coffee_db` at revision `20261207_0001` (`alembic upgrade 20261207_0001`)
    while capturing unindexed Act 2 baselines; upgrade to `20261218_0002` (`head`)
    for Act 3 and Gate 4.
  - Uses `IF NOT EXISTS` / `IF EXISTS` so upgrading after live on-camera
    `CREATE INDEX` commands in Act 3 succeeds cleanly without duplicate-index errors.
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
    """Create the 3 Gate 3 B-Tree indexes and refresh planner statistics."""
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
    op.execute("ANALYZE pickup_orders, order_items")


def downgrade() -> None:
    """Drop the 3 Gate 3 B-Tree indexes in reverse order (preserves all table rows)."""
    op.execute("DROP INDEX IF EXISTS idx_order_items_product_slug")
    op.execute("DROP INDEX IF EXISTS idx_pickup_orders_user_created_id")
    op.execute("DROP INDEX IF EXISTS idx_pickup_orders_branch_created")
    op.execute("ANALYZE pickup_orders, order_items")

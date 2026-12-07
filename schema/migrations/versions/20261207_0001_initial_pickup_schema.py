"""Initial Option B Release 1 Schema Proposal (Issue #3 / Issue #15)

Revision ID: 20261207_0001
Revises:
Create Date: 2026-12-07 06:40:00+00:00

Creates the 7 Option B tables aligned with site-docs/erd.md and Issue #15:
  - Replicated domain tables (6): users, branches, products, branch_stock,
    pickup_orders, order_items
  - Primary-only auth session table (1): user_sessions

Secondary composite benchmark indexes (e.g. pickup_orders(user_id, created_at) and
pickup_orders(branch_code, created_at)) are intentionally deferred to Gate 3
(coordinated with JC — PR #14) so unindexed baseline plans can be measured first.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "20261207_0001"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create Option B Release 1 tables in parent-before-child dependency order."""
    op.create_table(
        "users",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column(
            "is_synthetic",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("length(trim(email)) > 0", name=op.f("ck_users_email_non_empty")),
        sa.CheckConstraint(
            "length(password_hash) >= 20",
            name=op.f("ck_users_password_hash_min_len"),
        ),
        sa.CheckConstraint(
            "length(trim(full_name)) > 0",
            name=op.f("ck_users_full_name_non_empty"),
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )

    op.create_table(
        "branches",
        sa.Column("branch_code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint(
            "position >= 0",
            name=op.f("ck_branches_position_non_negative"),
        ),
        sa.PrimaryKeyConstraint("branch_code", name=op.f("pk_branches")),
        sa.UniqueConstraint("position", name=op.f("uq_branches_position")),
    )

    op.create_table(
        "products",
        sa.Column("product_slug", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("price_cents", sa.Integer(), nullable=False),
        sa.Column(
            "options_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "presentation",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(trim(category)) > 0",
            name=op.f("ck_products_category_non_empty"),
        ),
        sa.CheckConstraint(
            "position >= 0",
            name=op.f("ck_products_position_non_negative"),
        ),
        sa.CheckConstraint(
            "price_cents > 0",
            name=op.f("ck_products_price_positive"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(options_json) = 'object'",
            name=op.f("ck_products_options_json_object"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(presentation) = 'object'",
            name=op.f("ck_products_presentation_object"),
        ),
        sa.PrimaryKeyConstraint("product_slug", name=op.f("pk_products")),
        sa.UniqueConstraint("position", name=op.f("uq_products_position")),
    )

    op.create_table(
        "user_sessions",
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(token_hash) = 64",
            name=op.f("ck_user_sessions_token_hash_len"),
        ),
        sa.CheckConstraint(
            "expires_at > created_at",
            name=op.f("ck_user_sessions_expires_after_created"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.user_id"],
            name=op.f("fk_user_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("session_id", name=op.f("pk_user_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_user_sessions_token_hash")),
    )

    op.create_table(
        "branch_stock",
        sa.Column("branch_code", sa.Text(), nullable=False),
        sa.Column("product_slug", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "quantity >= 0",
            name=op.f("ck_branch_stock_quantity_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["branch_code"],
            ["branches.branch_code"],
            name=op.f("fk_branch_stock_branch_code_branches"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_slug"],
            ["products.product_slug"],
            name=op.f("fk_branch_stock_product_slug_products"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "branch_code",
            "product_slug",
            name=op.f("pk_branch_stock"),
        ),
    )

    op.create_table(
        "pickup_orders",
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("guest_receipt_token_hash", sa.Text(), nullable=True),
        sa.Column("branch_code", sa.Text(), nullable=False),
        sa.Column("pickup_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("total_cents", sa.BigInteger(), nullable=False),
        sa.Column(
            "is_synthetic",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(request_hash) = 64",
            name=op.f("ck_pickup_orders_request_hash_len"),
        ),
        sa.CheckConstraint(
            "guest_receipt_token_hash IS NULL OR length(guest_receipt_token_hash) = 64",
            name=op.f("ck_pickup_orders_guest_receipt_token_hash_len"),
        ),
        sa.CheckConstraint(
            "total_cents >= 0",
            name=op.f("ck_pickup_orders_total_non_negative"),
        ),
        # Single-clock rule (Codex P2 & Rei review): live checkout must compute created_at
        # and pickup_at from Primary PostgreSQL's transaction-constant `now()`
        # (`now() + make_interval(mins => :slot_minutes)`) so LAN clock skew cannot reject
        # ASAP orders; synthetic backfills pass both timestamps explicitly from one clock.
        sa.CheckConstraint(
            "pickup_at >= created_at",
            name=op.f("ck_pickup_orders_pickup_not_before_created"),
        ),
        sa.ForeignKeyConstraint(
            ["branch_code"],
            ["branches.branch_code"],
            name=op.f("fk_pickup_orders_branch_code_branches"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.user_id"],
            name=op.f("fk_pickup_orders_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("order_id", name=op.f("pk_pickup_orders")),
    )

    op.create_table(
        "order_items",
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("line_number", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("product_slug", sa.Text(), nullable=False),
        sa.Column("product_name", sa.Text(), nullable=False),
        sa.Column("quantity", sa.SmallInteger(), nullable=False),
        sa.Column("unit_price_cents", sa.Integer(), nullable=False),
        sa.Column(
            "selected_options",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "line_number >= 1",
            name=op.f("ck_order_items_line_number_positive"),
        ),
        sa.CheckConstraint(
            "quantity BETWEEN 1 AND 12",
            name=op.f("ck_order_items_quantity_range"),
        ),
        sa.CheckConstraint(
            "unit_price_cents > 0",
            name=op.f("ck_order_items_unit_price_positive"),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(selected_options) = 'object'",
            name=op.f("ck_order_items_selected_options_object"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["pickup_orders.order_id"],
            name=op.f("fk_order_items_order_id_pickup_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_slug"],
            ["products.product_slug"],
            name=op.f("fk_order_items_product_slug_products"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "order_id",
            "line_number",
            name=op.f("pk_order_items"),
        ),
    )


def downgrade() -> None:
    """Drop Option B Release 1 tables in reverse foreign-key dependency order."""
    op.drop_table("order_items")
    op.drop_table("pickup_orders")
    op.drop_table("branch_stock")
    op.drop_table("user_sessions")
    op.drop_table("products")
    op.drop_table("branches")
    op.drop_table("users")

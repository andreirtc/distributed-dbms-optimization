"""Initial Gate 1–2 Core Pickup Schema Proposal (Issue #3)

Revision ID: 20261207_0001
Revises:
Create Date: 2026-12-07 06:40:00+00:00

Creates the 10 proposed Tier 1 Core Pickup tables aligned with site-docs/erd.md
and Ralph's PR #8 pickup prototype. Secondary composite benchmark indexes are
intentionally deferred to Gate 3 (coordinated with JC — Issue #1).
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
    """Create Tier 1 Core Pickup tables in parent-before-child dependency order."""
    op.create_table(
        "categories",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("id >= 0", name=op.f("ck_categories_id_non_negative")),
        sa.CheckConstraint(
            "position >= 0",
            name=op.f("ck_categories_position_non_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_categories")),
        sa.UniqueConstraint("name", name=op.f("uq_categories_name")),
        sa.UniqueConstraint("position", name=op.f("uq_categories_position")),
    )

    op.create_table(
        "option_groups",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column(
            "multiple",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_option_groups")),
    )

    op.create_table(
        "branches",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint(
            "position >= 0",
            name=op.f("ck_branches_position_non_negative"),
        ),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_branches")),
        sa.UniqueConstraint("position", name=op.f("uq_branches_position")),
    )

    op.create_table(
        "products",
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("category", sa.SmallInteger(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("price_cents", sa.Integer(), nullable=False),
        sa.Column(
            "presentation",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.CheckConstraint(
            "category >= 0",
            name=op.f("ck_products_category_non_negative"),
        ),
        sa.CheckConstraint(
            "position >= 0",
            name=op.f("ck_products_position_non_negative"),
        ),
        sa.CheckConstraint(
            "price_cents > 0",
            name=op.f("ck_products_price_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["category"],
            ["categories.id"],
            name=op.f("fk_products_category_categories"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("slug", name=op.f("pk_products")),
        sa.UniqueConstraint("position", name=op.f("uq_products_position")),
    )

    op.create_table(
        "option_choices",
        sa.Column("group_code", sa.Text(), nullable=False),
        sa.Column("choice_number", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("surcharge_cents", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "choice_number >= 0",
            name=op.f("ck_option_choices_choice_number_non_negative"),
        ),
        sa.CheckConstraint(
            "surcharge_cents >= 0",
            name=op.f("ck_option_choices_surcharge_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["group_code"],
            ["option_groups.code"],
            name=op.f("fk_option_choices_group_code_option_groups"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "group_code",
            "choice_number",
            name=op.f("pk_option_choices"),
        ),
    )

    op.create_table(
        "product_option_groups",
        sa.Column("product_slug", sa.Text(), nullable=False),
        sa.Column("group_code", sa.Text(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint(
            "position >= 0",
            name=op.f("ck_product_option_groups_position_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["group_code"],
            ["option_groups.code"],
            name=op.f("fk_product_option_groups_group_code_option_groups"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_slug"],
            ["products.slug"],
            name=op.f("fk_product_option_groups_product_slug_products"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "product_slug",
            "group_code",
            name=op.f("pk_product_option_groups"),
        ),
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
            ["branches.code"],
            name=op.f("fk_branch_stock_branch_code_branches"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_slug"],
            ["products.slug"],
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
            "total_cents >= 0",
            name=op.f("ck_pickup_orders_total_non_negative"),
        ),
        sa.CheckConstraint(
            "pickup_at >= created_at",
            name=op.f("ck_pickup_orders_pickup_not_before_created"),
        ),
        sa.ForeignKeyConstraint(
            ["branch_code"],
            ["branches.code"],
            name=op.f("fk_pickup_orders_branch_code_branches"),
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
        sa.CheckConstraint(
            "line_number >= 0",
            name=op.f("ck_order_items_line_number_non_negative"),
        ),
        sa.CheckConstraint(
            "quantity BETWEEN 1 AND 12",
            name=op.f("ck_order_items_quantity_range"),
        ),
        sa.CheckConstraint(
            "unit_price_cents > 0",
            name=op.f("ck_order_items_unit_price_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["pickup_orders.order_id"],
            name=op.f("fk_order_items_order_id_pickup_orders"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["product_slug"],
            ["products.slug"],
            name=op.f("fk_order_items_product_slug_products"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "order_id",
            "line_number",
            name=op.f("pk_order_items"),
        ),
    )

    op.create_table(
        "order_item_options",
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("line_number", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("group_code", sa.Text(), nullable=False),
        sa.Column("choice_number", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("choice_label", sa.Text(), nullable=False),
        sa.Column("surcharge_cents", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "surcharge_cents >= 0",
            name=op.f("ck_order_item_options_surcharge_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["group_code", "choice_number"],
            ["option_choices.group_code", "option_choices.choice_number"],
            name=op.f("fk_order_item_options_group_code_option_choices"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "line_number"],
            ["order_items.order_id", "order_items.line_number"],
            name=op.f("fk_order_item_options_order_id_order_items"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "order_id",
            "line_number",
            "group_code",
            "choice_number",
            name=op.f("pk_order_item_options"),
        ),
    )


def downgrade() -> None:
    """Drop Tier 1 Core Pickup tables in reverse foreign-key dependency order."""
    op.drop_table("order_item_options")
    op.drop_table("order_items")
    op.drop_table("pickup_orders")
    op.drop_table("branch_stock")
    op.drop_table("product_option_groups")
    op.drop_table("option_choices")
    op.drop_table("products")
    op.drop_table("branches")
    op.drop_table("option_groups")
    op.drop_table("categories")

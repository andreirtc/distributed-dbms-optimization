"""SQLAlchemy 2.x ORM models for the Gate 1–2 Core Pickup Schema Proposal (Issue #3).

Status: PROPOSAL FOR TEAM & PROJECT-LEAD REVIEW.
Aligns with site-docs/erd.md and Ralph's local pickup prototype in PR #8
(experiments/kro-local/migrations/001_initial.sql), adding:
  - normalized `categories` lookup table (3NF)
  - DDL `CHECK (pickup_at >= created_at)` on `pickup_orders`
  - `is_synthetic` provenance flag on `pickup_orders`
  - explicit constraint naming conventions and `ON DELETE RESTRICT`

Secondary composite indexes for SQL benchmarking are intentionally deferred to Gate 3
(coordinated with JC — Issue #1) so unindexed baseline plans can be measured honestly.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Shared declarative base with deterministic PostgreSQL constraint names."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Category(Base):
    """Normalized catalog category lookup (0..4 matching catalog.json)."""

    __tablename__ = "categories"
    __table_args__ = (
        UniqueConstraint("name"),
        UniqueConstraint("position"),
        CheckConstraint("id >= 0", name="id_non_negative"),
        CheckConstraint("position >= 0", name="position_non_negative"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    products: Mapped[list[Product]] = relationship(back_populates="category_ref")


class Product(Base):
    """Coffee-shop or bakehouse menu item."""

    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("position"),
        CheckConstraint("category >= 0", name="category_non_negative"),
        CheckConstraint("position >= 0", name="position_non_negative"),
        CheckConstraint("price_cents > 0", name="price_positive"),
    )

    slug: Mapped[str] = mapped_column(Text, primary_key=True)
    category: Mapped[int] = mapped_column(
        SmallInteger,
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    price_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    presentation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)

    category_ref: Mapped[Category] = relationship(back_populates="products")
    option_group_links: Mapped[list[ProductOptionGroup]] = relationship(
        back_populates="product"
    )
    branch_stocks: Mapped[list[BranchStock]] = relationship(back_populates="product")


class OptionGroup(Base):
    """Named customization group (e.g., temperature, size, milk, toppings)."""

    __tablename__ = "option_groups"

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    multiple: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )

    choices: Mapped[list[OptionChoice]] = relationship(back_populates="group")
    product_links: Mapped[list[ProductOptionGroup]] = relationship(
        back_populates="group"
    )


class OptionChoice(Base):
    """Selectable option choice and centavo surcharge within an OptionGroup."""

    __tablename__ = "option_choices"
    __table_args__ = (
        CheckConstraint("choice_number >= 0", name="choice_number_non_negative"),
        CheckConstraint("surcharge_cents >= 0", name="surcharge_non_negative"),
    )

    group_code: Mapped[str] = mapped_column(
        Text,
        ForeignKey("option_groups.code", ondelete="RESTRICT"),
        primary_key=True,
    )
    choice_number: Mapped[int] = mapped_column(
        SmallInteger,
        primary_key=True,
        autoincrement=False,
    )
    label: Mapped[str] = mapped_column(Text, nullable=False)
    surcharge_cents: Mapped[int] = mapped_column(Integer, nullable=False)

    group: Mapped[OptionGroup] = relationship(back_populates="choices")


class ProductOptionGroup(Base):
    """Junction table listing allowed customization groups per product."""

    __tablename__ = "product_option_groups"
    __table_args__ = (
        CheckConstraint("position >= 0", name="position_non_negative"),
    )

    product_slug: Mapped[str] = mapped_column(
        Text,
        ForeignKey("products.slug", ondelete="RESTRICT"),
        primary_key=True,
    )
    group_code: Mapped[str] = mapped_column(
        Text,
        ForeignKey("option_groups.code", ondelete="RESTRICT"),
        primary_key=True,
    )
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    product: Mapped[Product] = relationship(back_populates="option_group_links")
    group: Mapped[OptionGroup] = relationship(back_populates="product_links")


class Branch(Base):
    """Physical pickup branch."""

    __tablename__ = "branches"
    __table_args__ = (
        UniqueConstraint("position"),
        CheckConstraint("position >= 0", name="position_non_negative"),
    )

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    stocks: Mapped[list[BranchStock]] = relationship(back_populates="branch")
    orders: Mapped[list[PickupOrder]] = relationship(back_populates="branch")


class BranchStock(Base):
    """Current lockable inventory count per (branch, product)."""

    __tablename__ = "branch_stock"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="quantity_non_negative"),
    )

    branch_code: Mapped[str] = mapped_column(
        Text,
        ForeignKey("branches.code", ondelete="RESTRICT"),
        primary_key=True,
    )
    product_slug: Mapped[str] = mapped_column(
        Text,
        ForeignKey("products.slug", ondelete="RESTRICT"),
        primary_key=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)

    branch: Mapped[Branch] = relationship(back_populates="stocks")
    product: Mapped[Product] = relationship(back_populates="branch_stocks")


class PickupOrder(Base):
    """Idempotent guest pickup order header and materialized receipt total."""

    __tablename__ = "pickup_orders"
    __table_args__ = (
        CheckConstraint("length(request_hash) = 64", name="request_hash_len"),
        CheckConstraint("total_cents >= 0", name="total_non_negative"),
        CheckConstraint("pickup_at >= created_at", name="pickup_not_before_created"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    branch_code: Mapped[str] = mapped_column(
        Text,
        ForeignKey("branches.code", ondelete="RESTRICT"),
        nullable=False,
    )
    pickup_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    branch: Mapped[Branch] = relationship(back_populates="orders")
    items: Mapped[list[OrderItem]] = relationship(back_populates="order")


class OrderItem(Base):
    """Order line item with purchase-time product name and unit price snapshot."""

    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("line_number >= 0", name="line_number_non_negative"),
        CheckConstraint("quantity BETWEEN 1 AND 12", name="quantity_range"),
        CheckConstraint("unit_price_cents > 0", name="unit_price_positive"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pickup_orders.order_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    line_number: Mapped[int] = mapped_column(
        SmallInteger,
        primary_key=True,
        autoincrement=False,
    )
    product_slug: Mapped[str] = mapped_column(
        Text,
        ForeignKey("products.slug", ondelete="RESTRICT"),
        nullable=False,
    )
    product_name: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    unit_price_cents: Mapped[int] = mapped_column(Integer, nullable=False)

    order: Mapped[PickupOrder] = relationship(back_populates="items")
    selected_options: Mapped[list[OrderItemOption]] = relationship(
        back_populates="order_item"
    )


class OrderItemOption(Base):
    """Selected customization option with purchase-time label and surcharge snapshot."""

    __tablename__ = "order_item_options"
    __table_args__ = (
        ForeignKeyConstraint(
            ["order_id", "line_number"],
            ["order_items.order_id", "order_items.line_number"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["group_code", "choice_number"],
            ["option_choices.group_code", "option_choices.choice_number"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("surcharge_cents >= 0", name="surcharge_non_negative"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    line_number: Mapped[int] = mapped_column(
        SmallInteger,
        primary_key=True,
        autoincrement=False,
    )
    group_code: Mapped[str] = mapped_column(Text, primary_key=True)
    choice_number: Mapped[int] = mapped_column(
        SmallInteger,
        primary_key=True,
        autoincrement=False,
    )
    choice_label: Mapped[str] = mapped_column(Text, nullable=False)
    surcharge_cents: Mapped[int] = mapped_column(Integer, nullable=False)

    order_item: Mapped[OrderItem] = relationship(back_populates="selected_options")

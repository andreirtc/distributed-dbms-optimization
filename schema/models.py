"""SQLAlchemy 2.x ORM models for the Option B Release 1 Schema Proposal (Issue #3 / Issue #15).

Status: UPDATED TO OPTION B FOR TEAM & PROJECT-LEAD REVIEW.
Aligns with site-docs/erd.md, Issue #15 (site-docs/learn/02-option-b-schema-and-sql.md),
and review feedback from Rei (PR #11/#14) and Codex (P2 ASAP single-clock note):
  - 6 core replicated domain tables: `users`, `branches`, `products`, `branch_stock`,
    `pickup_orders`, `order_items`
  - 1 Primary-only local cookie session table: `user_sessions`
  - Flexible drink/pastry options stored in JSONB (`products.options_json`,
    `order_items.selected_options`) rather than 5 over-normalized option/category tables
  - Explicit constraint naming conventions, explicit PKs on every table, zero sequences

Gate 3 composite B-Tree indexes are declared here and versioned in Alembic
Migration `20261218_0002` (keep `coffee_db` at `20261207_0001` for unindexed
Act 2 baselines, then upgrade to `20261218_0002` for Act 3 & Gate 4).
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
    Index,
    Integer,
    MetaData,
    SmallInteger,
    Text,
    UniqueConstraint,
    bindparam,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql.elements import ColumnElement


NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def pickup_order_timestamps(
    slot_minutes: int,
) -> tuple[ColumnElement[Any], ColumnElement[Any]]:
    """Return SQL expressions `(created_at, pickup_at)` from Primary PostgreSQL's single clock.

    PostgreSQL's `now()` is `transaction_timestamp()` (constant throughout the transaction),
    so `created_at = now()` and `pickup_at = now() + make_interval(mins => :slot_minutes)`
    guarantee that ASAP orders (`slot_minutes = 0`) always satisfy
    `CHECK (pickup_at >= created_at)` even with LAN clock skew between Windows 1 and Windows 3.
    """
    if type(slot_minutes) is not int or slot_minutes < 0:
        raise ValueError("slot_minutes must be a non-negative integer (e.g. 0, 30, 60).")
    offset_expr = text("make_interval(mins => :slot_minutes)").bindparams(
        bindparam("slot_minutes", value=slot_minutes, type_=Integer)
    )
    return func.now(), func.now() + offset_expr


class Base(DeclarativeBase):
    """Shared declarative base with deterministic PostgreSQL constraint names."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class User(Base):
    """Release 1 local customer account (no cloud identity provider)."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email"),
        CheckConstraint("length(trim(email)) > 0", name="email_non_empty"),
        CheckConstraint("length(password_hash) >= 20", name="password_hash_min_len"),
        CheckConstraint("length(trim(full_name)) > 0", name="full_name_non_empty"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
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

    sessions: Mapped[list[UserSession]] = relationship(back_populates="user")
    orders: Mapped[list[PickupOrder]] = relationship(back_populates="user")


class UserSession(Base):
    """Primary-only local HttpOnly session cookie record (excluded from logical replication)."""

    __tablename__ = "user_sessions"
    __table_args__ = (
        UniqueConstraint("token_hash"),
        CheckConstraint("length(token_hash) = 64", name="token_hash_len"),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    user: Mapped[User] = relationship(back_populates="sessions")


class Branch(Base):
    """Physical pickup branch (`sta-mesa`, `valenzuela`, `quezon-city`)."""

    __tablename__ = "branches"
    __table_args__ = (
        UniqueConstraint("position"),
        CheckConstraint("position >= 0", name="position_non_negative"),
    )

    branch_code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    stocks: Mapped[list[BranchStock]] = relationship(back_populates="branch")
    orders: Mapped[list[PickupOrder]] = relationship(back_populates="branch")


class Product(Base):
    """Coffee-shop or bakehouse menu item with JSONB option definitions."""

    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("position"),
        CheckConstraint("length(trim(category)) > 0", name="category_non_empty"),
        CheckConstraint("position >= 0", name="position_non_negative"),
        CheckConstraint("price_cents > 0", name="price_positive"),
        CheckConstraint("jsonb_typeof(options_json) = 'object'", name="options_json_object"),
        CheckConstraint("jsonb_typeof(presentation) = 'object'", name="presentation_object"),
    )

    product_slug: Mapped[str] = mapped_column(Text, primary_key=True)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    price_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    options_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    presentation: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )

    branch_stocks: Mapped[list[BranchStock]] = relationship(back_populates="product")


class BranchStock(Base):
    """Current lockable inventory balance per `(branch_code, product_slug)`."""

    __tablename__ = "branch_stock"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="quantity_non_negative"),
    )

    branch_code: Mapped[str] = mapped_column(
        Text,
        ForeignKey("branches.branch_code", ondelete="RESTRICT"),
        primary_key=True,
    )
    product_slug: Mapped[str] = mapped_column(
        Text,
        ForeignKey("products.product_slug", ondelete="RESTRICT"),
        primary_key=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)

    branch: Mapped[Branch] = relationship(back_populates="stocks")
    product: Mapped[Product] = relationship(back_populates="branch_stocks")


class PickupOrder(Base):
    """Idempotent pickup order header (supports logged-in users and guest checkout)."""

    __tablename__ = "pickup_orders"
    __table_args__ = (
        CheckConstraint("length(request_hash) = 64", name="request_hash_len"),
        CheckConstraint(
            "guest_receipt_token_hash IS NULL OR length(guest_receipt_token_hash) = 64",
            name="guest_receipt_token_hash_len",
        ),
        CheckConstraint("total_cents >= 0", name="total_non_negative"),
        # Single-clock rule (Codex P2 & Rei review): live checkout must derive created_at and
        # pickup_at from Primary PostgreSQL's `now()` (e.g. pickup_order_timestamps(slot_mins))
        # so LAN clock skew cannot reject ASAP orders; synthetic backfills pass both explicitly.
        CheckConstraint("pickup_at >= created_at", name="pickup_not_before_created"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.user_id", ondelete="RESTRICT"),
        nullable=True,
    )
    guest_receipt_token_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    branch_code: Mapped[str] = mapped_column(
        Text,
        ForeignKey("branches.branch_code", ondelete="RESTRICT"),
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

    user: Mapped[User | None] = relationship(back_populates="orders")
    branch: Mapped[Branch] = relationship(back_populates="orders")
    items: Mapped[list[OrderItem]] = relationship(back_populates="order")


# Gate 3 composite B-Tree indexes (versioned in Alembic Migration 20261218_0002;
# declared here so `alembic check` / autogenerate stay in sync with PostgreSQL).
Index(
    "idx_pickup_orders_branch_created",
    PickupOrder.branch_code,
    PickupOrder.created_at.desc(),
)
Index(
    "idx_pickup_orders_user_created_id",
    PickupOrder.user_id,
    PickupOrder.created_at.desc(),
    PickupOrder.order_id.desc(),
    postgresql_where=text("user_id IS NOT NULL"),
)


class OrderItem(Base):
    """Receipt line item with purchase-time product, price, and JSONB option snapshots."""

    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("line_number >= 1", name="line_number_positive"),
        CheckConstraint("quantity BETWEEN 1 AND 12", name="quantity_range"),
        CheckConstraint("unit_price_cents > 0", name="unit_price_positive"),
        CheckConstraint(
            "jsonb_typeof(selected_options) = 'object'",
            name="selected_options_object",
        ),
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
        ForeignKey("products.product_slug", ondelete="RESTRICT"),
        nullable=False,
    )
    product_name: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    unit_price_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    selected_options: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )

    order: Mapped[PickupOrder] = relationship(back_populates="items")


Index(
    "idx_order_items_product_slug",
    OrderItem.product_slug,
)

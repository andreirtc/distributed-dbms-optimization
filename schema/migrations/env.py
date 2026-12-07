"""Alembic migration environment for the Distributed Coffee Shop DBMS project.

- Offline mode (`alembic -c schema/alembic.ini upgrade head --sql`):
  Generates PostgreSQL 18 DDL without connecting to a live database or needing credentials.
- Online mode (`alembic -c schema/alembic.ini upgrade head`):
  Resolves connection settings in priority order:
    1. `MIGRATION_DATABASE_URL` (preferred for Gate 2+ so the Alembic migration role stays
       separate from FastAPI's least-privilege `DATABASE_URL` app role),
    2. `DATABASE_URL` (fallback SQLAlchemy URL; URL-encode special chars like `@` as `%40`),
    3. Standard PostgreSQL environment variables (`PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD`,
       `PGDATABASE`) — recommended when your password contains `@`, `#`, `%`, or spaces.
  Enforces a localhost-only guardrail during Gates 1–3 (override in Gate 4 LAN integration
  with `ALLOW_NON_LOCALHOST_MIGRATION=1`).
"""

from __future__ import annotations

from logging.config import fileConfig
import os

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine.url import URL, make_url

from schema.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
OFFLINE_DEFAULT_URL = "postgresql+psycopg://"


def _resolve_database_url(*, offline: bool) -> URL | str:
    raw_url = (
        os.environ.get("MIGRATION_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or config.get_main_option("sqlalchemy.url")
    )
    if raw_url:
        parsed = make_url(raw_url)
    elif os.environ.get("PGDATABASE") or os.environ.get("PGPASSWORD"):
        port_raw = os.environ.get("PGPORT", "5432")
        try:
            port = int(port_raw)
        except ValueError as exc:
            raise RuntimeError(f"PGPORT must be an integer, got '{port_raw}'.") from exc
        parsed = URL.create(
            drivername="postgresql+psycopg",
            username=os.environ.get("PGUSER", "postgres"),
            password=os.environ.get("PGPASSWORD"),
            host=os.environ.get("PGHOST", "localhost"),
            port=port,
            database=os.environ.get("PGDATABASE", "coffee_db"),
        )
    else:
        if offline:
            return OFFLINE_DEFAULT_URL
        raise RuntimeError(
            "Database connection settings are required for online migrations. "
            "Set MIGRATION_DATABASE_URL (preferred), DATABASE_URL, or "
            "PGHOST/PGPORT/PGUSER/PGDATABASE/PGPASSWORD (recommended if your password "
            "contains special characters like '@')."
        )

    if not parsed.drivername.startswith("postgresql"):
        raise RuntimeError(
            f"Unsupported database dialect '{parsed.drivername}'. "
            "This project targets local PostgreSQL 18.x only."
        )

    if not offline:
        allow_remote = os.environ.get("ALLOW_NON_LOCALHOST_MIGRATION") == "1"
        if parsed.host not in LOCAL_HOSTS and not allow_remote:
            if parsed.host and "@" in parsed.host:
                raise RuntimeError(
                    "Invalid migration database URL host detected (looks like an unescaped '@' "
                    "inside your password). Use PGPASSWORD with PGDATABASE=coffee_db instead "
                    "(see schema/README.md), or URL-encode '@' as '%40' in the URL."
                )
            raise RuntimeError(
                f"Refusing to migrate non-local host '{parsed.host}' during Gates 1–3. "
                "Keep migrations on localhost/127.0.0.1, or explicitly set "
                "ALLOW_NON_LOCALHOST_MIGRATION=1 for approved Gate 4 LAN rollout."
            )

    return parsed


def run_migrations_offline() -> None:
    """Emit PostgreSQL DDL SQL to stdout without opening a database connection."""
    url = _resolve_database_url(offline=True)
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live local PostgreSQL database."""
    url = _resolve_database_url(offline=False)
    connectable = create_engine(url, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

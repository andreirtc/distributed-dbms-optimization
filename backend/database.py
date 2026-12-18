from fastapi import HTTPException, Request
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url


def open_engine(database_url: str, *, read_only: bool = False) -> Engine:
    url = make_url(database_url)
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    if url.drivername != "postgresql+psycopg":
        raise ValueError("DATABASE_URL must use PostgreSQL with psycopg.")
    return create_engine(
        url,
        hide_parameters=True,
        pool_pre_ping=True,
        pool_timeout=5,
        connect_args={
            "connect_timeout": 5,
            "options": "-c statement_timeout=5s" + (" -c default_transaction_read_only=on" if read_only else ""),
        },
    )


def database(request: Request, *, read_only: bool = False) -> Engine:
    engine = request.app.state.read_engine if read_only else request.app.state.engine
    if engine is None:
        raise HTTPException(503, "The local database is unavailable.")
    return engine

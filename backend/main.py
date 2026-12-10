from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError

from . import auth, orders
from .database import database, open_engine


STOREFRONT = Path(__file__).resolve().parents[1] / "frontend" / "dist" / "index.html"


def create_app(
    database_url: str | None = None,
    storefront_origin: str | None = None,
    storefront_path: Path = STOREFRONT,
) -> FastAPI:
    url = os.environ.get("DATABASE_URL") if database_url is None else database_url
    engine = open_engine(url) if url else None

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            if engine is not None:
                engine.dispose()

    app = FastAPI(title="kro. local pickup", lifespan=lifespan)
    app.state.engine = engine
    app.state.storefront_origin = (
        storefront_origin or os.environ.get("STOREFRONT_ORIGIN", "http://127.0.0.1:8000")
    ).rstrip("/")
    app.state.auth_limiter = auth.AuthLimiter()

    @app.get("/", include_in_schema=False)
    def storefront():
        if not storefront_path.is_file():
            raise HTTPException(503, "Run python frontend/build.py first.")
        return FileResponse(storefront_path, media_type="text/html")

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/health", tags=["health"])
    def readiness(request: Request) -> dict[str, str]:
        with database(request).connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok"}

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, problem: RequestValidationError):
        # Pydantic's raw input can contain passwords or other private request data.
        errors = [
            {key: error[key] for key in ("loc", "msg", "type")}
            for error in problem.errors()
        ]
        return JSONResponse({"detail": errors}, status_code=422)

    async def unavailable(_request: Request, _error: Exception):
        return JSONResponse({"detail": "The local database is unavailable."}, status_code=503)

    app.add_exception_handler(OperationalError, unavailable)
    app.add_exception_handler(PoolTimeoutError, unavailable)

    @app.middleware("http")
    async def private_responses(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(("/api/v1/auth/", "/api/v1/orders", "/api/v1/me/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(auth.router)
    app.include_router(orders.router)
    return app


app = create_app()

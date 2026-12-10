from collections import OrderedDict
from hashlib import sha256
import re
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from typing import Annotated
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection

from schema.models import User, UserSession

from .database import database


router = APIRouter(prefix="/api/v1/auth", tags=["accounts"])
users = User.__table__
sessions = UserSession.__table__
SESSION_COOKIE = "kro_session"
SESSION_SECONDS = 12 * 60 * 60
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
dummy_hash = hasher.hash(token_urlsafe(32))


class AuthLimiter:
    """Bounded, per-process rate limit for the single-worker Gate 2 server."""

    def __init__(self):
        self.windows = OrderedDict()
        self.lock = Lock()

    def check(self, request: Request) -> None:
        key = (request.url.path, request.client.host if request.client else "")
        now = monotonic()
        with self.lock:
            while self.windows and next(iter(self.windows.values()))[0] <= now:
                self.windows.popitem(last=False)
            expires, attempts = self.windows.get(key, (now + 60, 0))
            if attempts >= 20:
                raise HTTPException(429, "Try again in a minute.", headers={"Retry-After": "60"})
            self.windows[key] = (expires, attempts + 1)
            if len(self.windows) > 2048:
                self.windows.popitem(last=False)


def require_private_transport(request: Request) -> None:
    if request.url.scheme == "https":
        return
    if request.url.hostname not in LOOPBACK or not request.client or request.client.host not in LOOPBACK:
        raise HTTPException(403, "Use HTTPS for account and order requests outside localhost.")


def require_storefront_origin(request: Request) -> None:
    require_private_transport(request)
    origin = request.headers.get("origin")
    fetch_site = request.headers.get("sec-fetch-site")
    if (
        origin is not None and origin != request.app.state.storefront_origin
        or fetch_site not in (None, "same-origin")
    ):
        raise HTTPException(403, "Request origin does not match the storefront.")


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Annotated[str, Field(max_length=254)]
    password: SecretStr

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().casefold()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", normalized):
            raise ValueError("Enter a valid email address.")
        return normalized

    @field_validator("password")
    @classmethod
    def bound_password(cls, value: SecretStr) -> SecretStr:
        if not 1 <= len(value.get_secret_value()) <= 128:
            raise ValueError("Password must contain 1–128 characters.")
        return value


class Registration(Credentials):
    full_name: Annotated[str, Field(min_length=1, max_length=120)]

    @field_validator("full_name", mode="before")
    @classmethod
    def strip_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("password")
    @classmethod
    def minimum_password(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 8:
            raise ValueError("Use at least 8 characters.")
        return value


def token_digest(token: str | None) -> str | None:
    if token and re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return sha256(token.encode("ascii")).hexdigest()
    return None


def session_user(conn: Connection, request: Request) -> UUID | None:
    digest = token_digest(request.cookies.get(SESSION_COOKIE))
    if digest is None:
        return None
    return conn.scalar(
        select(sessions.c.user_id).where(
            sessions.c.token_hash == digest, sessions.c.expires_at > func.now()
        )
    )


def clear_session_cookie(request: Request, response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="lax", secure=request.url.scheme == "https")


@router.post("/register", status_code=201, dependencies=[Depends(require_storefront_origin)])
def register(payload: Registration, request: Request):
    request.app.state.auth_limiter.check(request)
    engine = database(request)
    password_hash = hasher.hash(payload.password.get_secret_value())
    with engine.begin() as conn:
        created = conn.execute(
            pg_insert(users).values(
                user_id=uuid4(), email=payload.email, password_hash=password_hash, full_name=payload.full_name
            ).on_conflict_do_nothing(index_elements=[users.c.email]).returning(
                users.c.user_id, users.c.email, users.c.full_name
            )
        ).mappings().one_or_none()
        if created is None:
            raise HTTPException(409, "This email is already registered.")
    return dict(created)


@router.post("/login", dependencies=[Depends(require_storefront_origin)])
def login(payload: Credentials, request: Request, response: Response):
    request.app.state.auth_limiter.check(request)
    engine = database(request)
    with engine.connect() as conn:
        user = conn.execute(select(users).where(users.c.email == payload.email)).mappings().one_or_none()
    try:
        hasher.verify(user["password_hash"] if user else dummy_hash, payload.password.get_secret_value())
    except (VerificationError, InvalidHashError):
        raise HTTPException(401, "Invalid email or password.") from None
    if user is None:
        raise HTTPException(401, "Invalid email or password.")

    token = token_urlsafe(32)
    old_digest = token_digest(request.cookies.get(SESSION_COOKIE))
    with engine.begin() as conn:
        if old_digest is not None:
            conn.execute(delete(sessions).where(sessions.c.token_hash == old_digest))
        conn.execute(insert(sessions).values(
            session_id=uuid4(), user_id=user["user_id"], token_hash=token_digest(token),
            expires_at=func.now() + text("interval '12 hours'"),
        ))
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="lax",
        secure=request.url.scheme == "https",
    )
    return {key: user[key] for key in ("user_id", "email", "full_name")}


@router.post("/logout", status_code=204, dependencies=[Depends(require_storefront_origin)])
def logout(request: Request):
    digest = token_digest(request.cookies.get(SESSION_COOKIE))
    if digest is not None:
        with database(request).begin() as conn:
            conn.execute(delete(sessions).where(sessions.c.token_hash == digest))
    response = Response(status_code=204)
    clear_session_cookie(request, response)
    return response

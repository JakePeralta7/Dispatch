"""Fail-closed setup gate and CSRF enforcement as HTTP middleware.

Order per request: safe methods and non-API paths pass; the setup
allowlist passes the gate; every other /api/v1 path requires completed
setup (403 setup_incomplete). Mutating API requests then require a valid
double-submit CSRF token (403 csrf_invalid carrying a fresh cookie so the
frontend can retry once).

Bearer API tokens (Task 12) reintroduce a narrow CSRF exemption: CSRF is
waived only when the presented Bearer token actually validates in the
database -- an invalid, expired, or revoked token waives nothing, and
login/logout/setup paths are never exempt. A validated token calling an
admin/setup/token-management prefix is refused here with 403
``scope_forbidden`` (``get_current_user`` enforces the same rule again
for direct dependency calls).
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import cast

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.csrf import csrf_valid, fresh_csrf_token, set_csrf_cookie
from app.auth.setup import is_setup_completed
from app.auth.tokens import (
    bearer_plaintext,
    is_csrf_never_exempt_path,
    is_token_forbidden_path,
    validate_token,
)
from app.db import (
    create_engine,
    create_engine_from_settings,
    create_session_factory,
    get_session,
)
from app.errors import problem_response

logger = logging.getLogger("dispatch.auth.middleware")

API_PREFIX = "/api/v1"
HEALTH_PATH = f"{API_PREFIX}/healthz"
READY_PATH = f"{API_PREFIX}/readyz"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# (method, path) pairs reachable while setup is incomplete. Everything
# else under /api/v1 is 403 setup_incomplete until setup completes.
ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", HEALTH_PATH),
        ("GET", READY_PATH),
        ("GET", f"{API_PREFIX}/setup/status"),
        ("POST", f"{API_PREFIX}/setup/bootstrap"),
        ("GET", f"{API_PREFIX}/auth/csrf"),
        # Public SSO probe ({enabled} only): the login page needs it
        # before/without setup state, like the CSRF issuer above. The
        # login/callback pair stays setup-gated like every other path.
        ("GET", f"{API_PREFIX}/auth/oidc/config"),
    }
)


def _lazy_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """Fallback factory from settings, for apps serving without lifespan."""
    settings = getattr(request.app.state, "settings", None)
    database_url = getattr(settings, "database_url", None) or (
        "postgresql+asyncpg://dispatch:dispatch@localhost:5432/dispatch"
    )
    engine = (
        create_engine_from_settings(settings)
        if settings is not None and database_url == getattr(settings, "database_url", None)
        else create_engine(database_url)
    )
    request.app.state.engine = engine
    factory = create_session_factory(engine)
    request.app.state.session_factory = factory
    return factory


@asynccontextmanager
async def _borrowed_override_session(
    request: Request,
) -> AsyncIterator[AsyncSession | None]:
    """Yield a session from a get_session override, if one is installed.

    Test fixtures override get_session with a factory-bound generator; the
    gate reuses it instead of opening a second engine per app instance.
    Yields None when there is no override.
    """
    override = request.app.dependency_overrides.get(get_session)
    if override is None:
        yield None
        return
    try:
        has_params = bool(inspect.signature(override).parameters)
    except TypeError, ValueError:
        has_params = False
    produced = override(request) if has_params else override()
    if inspect.isasyncgen(produced):
        session = cast(AsyncSession, await anext(produced))
        try:
            yield session
        finally:
            await produced.aclose()
        return
    if inspect.isawaitable(produced):
        session = cast(AsyncSession, await produced)
        try:
            yield session
        finally:
            await session.close()
        return
    session = cast(AsyncSession, produced)
    try:
        yield session
    finally:
        await session.close()


@asynccontextmanager
async def _any_session(
    request: Request,
) -> AsyncIterator[AsyncSession]:
    """Yield some session for read-only gate checks (factory, override, lazy)."""
    factory: async_sessionmaker[AsyncSession] | None = getattr(
        request.app.state, "session_factory", None
    )
    if factory is not None:
        async with factory() as db:
            yield db
        return
    async with _borrowed_override_session(request) as borrowed:
        if borrowed is not None:
            yield borrowed
            return
    factory = _lazy_session_factory(request)
    async with factory() as db:
        yield db


async def _token_validates(request: Request) -> bool:
    """Whether the request carries a Bearer token that validates (DB lookup).

    Failures fail closed: any error means no exemption and no scope
    shortcut, leaving the normal CSRF/auth chain to answer.
    """
    plaintext = bearer_plaintext(request)
    if plaintext is None:
        return False
    try:
        async with _any_session(request) as db:
            return await validate_token(db, plaintext) is not None
    except Exception:
        logger.exception("token validation failed; treating the token as invalid")
        return False


async def _setup_completed(request: Request) -> bool:
    """Per-request completed check: lifespan factory, override, then lazy."""
    factory: async_sessionmaker[AsyncSession] | None = getattr(
        request.app.state, "session_factory", None
    )
    if factory is not None:
        async with factory() as db:
            return await is_setup_completed(db)
    async with _borrowed_override_session(request) as borrowed:
        if borrowed is not None:
            return await is_setup_completed(borrowed)
    factory = _lazy_session_factory(request)
    async with factory() as db:
        return await is_setup_completed(db)


def _error_response(request: Request, code: str, message: str, status: int) -> JSONResponse:
    """Guard short-circuit error in the same envelope as handler errors."""
    return problem_response(request, status=status, code=code, message=message)


def register_guards(app: FastAPI) -> None:
    """Attach the fail-closed + CSRF guard middleware to *app*."""

    @app.middleware("http")
    async def setup_and_csrf_guard(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        path = request.url.path
        method = request.method
        if not path.startswith(API_PREFIX):
            return await call_next(request)

        token_valid = bearer_plaintext(request) is not None and await _token_validates(request)
        if token_valid and is_token_forbidden_path(path):
            return _error_response(
                request, "scope_forbidden", "API tokens cannot call this endpoint.", 403
            )

        if (method, path) not in ALLOWLIST:
            try:
                completed = await _setup_completed(request)
            except Exception:
                logger.exception("setup gate check failed; failing closed")
                completed = False
            if not completed:
                return _error_response(request, "setup_incomplete", "Setup is not complete.", 403)

        csrf_exempt = token_valid and not is_csrf_never_exempt_path(path)
        if method not in SAFE_METHODS and not csrf_exempt and not csrf_valid(request):
            response = _error_response(
                request, "csrf_invalid", "CSRF token missing or invalid.", 403
            )
            set_csrf_cookie(response, request, fresh_csrf_token(request))
            return response
        return await call_next(request)

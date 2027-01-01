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
import re
import time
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
from app.db import ensure_session_factory, get_session
from app.errors import problem_response

logger = logging.getLogger("dispatch.auth.middleware")

API_PREFIX = "/api/v1"
HEALTH_PATH = f"{API_PREFIX}/healthz"
READY_PATH = f"{API_PREFIX}/readyz"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# Canonical OIDC aliases live outside /api/v1 but must get the same
# setup-gate / CSRF / token-scope protection as their v1 counterparts.
OIDC_ALIAS_PREFIX = "/api/auth/oidc"

# The public form submission and the public share unlock are the non-Bearer
# CSRF exemptions: both are capability-token endpoints that never read a
# session or cookie (the token in the path is the only authorization),
# exactly like the WS ticket exception is scoped to its own route. The
# patterns mirror each service's token alphabet/length so no other path can
# ever match them.
PUBLIC_FORM_SUBMIT_PATTERN = re.compile(r"^/api/v1/public/forms/[A-Za-z0-9_-]{20,200}/submissions$")
PUBLIC_SHARE_UNLOCK_PATTERN = re.compile(r"^/api/v1/public/shares/[A-Za-z0-9_-]{20,200}/unlock$")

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
        ("GET", f"{OIDC_ALIAS_PREFIX}/config"),
    }
)


#: How long a cached "setup incomplete" answer is trusted. A completed
#: answer is terminal (setup only moves forward), so it never expires; an
#: incomplete one is re-read after this window because a sibling replica may
#: have completed setup meanwhile.
SETUP_CACHE_TTL_SECONDS = 5.0


class SetupCompletionCache:
    """``app.state`` memo of the fail-closed setup gate's answer.

    Without it every ``/api/v1`` request outside the allowlist runs
    ``is_setup_completed`` (up to two queries). The lifespan primes the
    value at startup, the bootstrap handler flips it on success, and the
    middleware refills it lazily, so the steady state costs no query.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = SETUP_CACHE_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self.completed: bool | None = None
        self.checked_at: float = 0.0

    def prime(self, completed: bool) -> None:
        """Store *completed* as the answer as of now."""
        self.completed = completed
        self.checked_at = self._clock()

    def cached(self) -> bool | None:
        """The still-trustworthy cached answer, or None when a read is due."""
        if self.completed is None:
            return None
        if self.completed:
            return True
        if self._clock() - self.checked_at < self.ttl_seconds:
            return False
        return None


def setup_cache(app: FastAPI) -> SetupCompletionCache:
    """Return *app*'s setup-completion cache, creating it on first use."""
    cache = getattr(app.state, "setup_cache", None)
    if cache is None:
        cache = SetupCompletionCache()
        app.state.setup_cache = cache
    return cache


def mark_setup_completed(app: FastAPI) -> None:
    """Flip the cache after the bootstrap handler completes setup."""
    setup_cache(app).prime(True)


async def prime_setup_cache(app: FastAPI) -> None:
    """Read setup completion once and cache it (lifespan startup step)."""
    factory = ensure_session_factory(app)
    async with factory() as db:
        completed = await is_setup_completed(db)
    setup_cache(app).prime(completed)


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
    factory = ensure_session_factory(request.app)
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


async def _query_setup_completed(request: Request) -> bool:
    """Read completed state from the database (factory, override, then lazy)."""
    factory: async_sessionmaker[AsyncSession] | None = getattr(
        request.app.state, "session_factory", None
    )
    if factory is not None:
        async with factory() as db:
            return await is_setup_completed(db)
    async with _borrowed_override_session(request) as borrowed:
        if borrowed is not None:
            return await is_setup_completed(borrowed)
    factory = ensure_session_factory(request.app)
    async with factory() as db:
        return await is_setup_completed(db)


async def _setup_completed(request: Request) -> bool:
    """Cached completed check: the app.state memo, then one DB read on a miss."""
    cache = setup_cache(request.app)
    cached = cache.cached()
    if cached is not None:
        return cached
    completed = await _query_setup_completed(request)
    cache.prime(completed)
    return completed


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
        if not path.startswith(API_PREFIX) and not path.startswith(OIDC_ALIAS_PREFIX):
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

        csrf_exempt = (
            method == "POST"
            and (
                PUBLIC_FORM_SUBMIT_PATTERN.fullmatch(path) is not None
                or PUBLIC_SHARE_UNLOCK_PATTERN.fullmatch(path) is not None
            )
        ) or (token_valid and not is_csrf_never_exempt_path(path))
        if method not in SAFE_METHODS and not csrf_exempt and not csrf_valid(request):
            response = _error_response(
                request, "csrf_invalid", "CSRF token missing or invalid.", 403
            )
            set_csrf_cookie(response, request, fresh_csrf_token(request))
            return response
        return await call_next(request)

"""Authentication dependencies: the real session-cookie lookup.

Replaces the Task 4 stub in place (app/api/deps.py re-exports this module).
The dependency_overrides[get_current_user] test seam is unaffected: tests
may still substitute a CurrentUser wholesale.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.mfa_policy import live_mfa_state
from app.auth.sessions import SESSION_COOKIE, authenticate_session
from app.auth.tokens import (
    SAFE_METHODS,
    authenticate_token,
    bearer_plaintext,
    is_token_forbidden_path,
)
from app.config import Settings
from app.db import get_session
from app.errors import AppError, forbidden
from app.models import Session, User, utcnow


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """The authenticated caller, with the login session when there is one.

    Token-authenticated callers carry ``auth_method="token"`` plus the
    token's scopes and id; session callers keep the defaults, so existing
    constructions (tests, Task 9/10 code) keep compiling unchanged.
    """

    user: User
    session: Session | None = None
    auth_method: str = "session"
    token_scopes: tuple[str, ...] = ()
    api_token_id: int | None = None
    #: sha256 of the raw session-cookie value (the Session row's
    #: token_hash), carried additively so ticket minting can bind the
    #: credential fingerprint without re-reading the cookie.
    session_token_hash: str | None = None


async def load_user_locked(
    db: AsyncSession,
    *,
    user_id: int | None = None,
    username: str | None = None,
) -> User | None:
    """Load a user FOR UPDATE, re-reading the row fresh after the lock.

    `populate_existing=True` is load-bearing on credential paths: when the
    row is already in this session's identity map (e.g. loaded by
    `get_current_user` earlier in the same request), a plain re-select
    returns the stale in-memory state and verification/mutation could run
    against a pre-lock password hash even though the lock waited for a
    concurrent reset to commit. Every locked credential loader must use
    this helper so the row is always refreshed post-lock.
    """
    if (user_id is None) == (username is None):
        raise ValueError("exactly one of user_id / username is required")
    stmt = select(User)
    stmt = (
        stmt.where(User.id == user_id)
        if user_id is not None
        else stmt.where(User.username == username)
    )
    stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(stmt)


def _unauthorized() -> AppError:
    return AppError("unauthorized", "Authentication required.", 401)


def _settings(request: Request) -> Settings:
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


#: Paths a half-authenticated session may still call. Management itself is
#: always reachable so a user can enroll, verify, regenerate or disable, and
#: can sign out; /auth/me is deliberately NOT here while a challenge is
#: pending, so the SPA's auth guard treats the session as signed out and
#: returns to the challenge page instead of rendering the shell.
_MFA_PENDING_ALLOWED_PATHS = frozenset(
    {
        "/api/v1/auth/logout",
        "/api/v1/auth/csrf",
    }
)


def _mfa_path_allowed(path: str, *, setup_required: bool) -> bool:
    if path == "/api/v1/auth/mfa" or path.startswith("/api/v1/auth/mfa/"):
        return True
    if path in _MFA_PENDING_ALLOWED_PATHS:
        return True
    if not setup_required:
        return False
    # A setup-restricted session may see who it is, and review and revoke
    # its own sessions (a stolen device is exactly what it should be able
    # to cut), but nothing else.
    return path == "/api/v1/auth/me" or path.startswith("/api/v1/auth/sessions")


async def get_current_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> CurrentUser:
    """Resolve the session cookie (or a Bearer API token) to a user.

    A Bearer header takes the token path: a token that does not validate
    is the uniform 401 and never falls back to the session cookie. Valid
    tokens are then refused with ``scope_forbidden`` on admin/setup/token-
    management prefixes, and with ``insufficient_scope`` when a read-only
    token attempts an unsafe method. Session resolution is unchanged.
    CSRF is enforced by middleware before this dependency runs; the
    middleware waives it only for a token that actually validates.
    """
    raw_token = bearer_plaintext(request)
    if raw_token is not None:
        resolved_token = await authenticate_token(db, raw_token)
        if resolved_token is None:
            raise _unauthorized()
        token_row, token_user = resolved_token
        if token_user.is_disabled:
            raise AppError("account_disabled", "This account is disabled.", 401)
        if is_token_forbidden_path(request.url.path):
            raise AppError(
                "scope_forbidden",
                "API tokens cannot call this endpoint.",
                403,
            )
        scopes = tuple(token_row.scopes or ())
        if request.method in SAFE_METHODS:
            if "read" not in scopes and "write" not in scopes:
                raise AppError("insufficient_scope", "This token cannot read.", 403)
        elif "write" not in scopes:
            raise AppError(
                "insufficient_scope",
                "This token is read-only; a write-scope token is required.",
                403,
            )
        token_state = await live_mfa_state(
            db,
            token_user,
            _settings(request),
            utcnow(),
            session_verified=True,
            fallback_started_at=token_row.created_at,
        )
        if token_state == "setup":
            raise AppError(
                "mfa_setup_required",
                "Set up multi-factor authentication to continue.",
                403,
            )
        return CurrentUser(
            user=token_user,
            session=None,
            auth_method="token",
            token_scopes=scopes,
            api_token_id=token_row.id,
        )
    raw_session = request.cookies.get(SESSION_COOKIE)
    if not raw_session:
        raise _unauthorized()
    resolved = await authenticate_session(db, raw_session)
    if resolved is None:
        raise _unauthorized()
    session, user = resolved
    if user.is_disabled:
        raise AppError("account_disabled", "This account is disabled.", 401)
    # The setup restriction is evaluated live, not read from the session
    # stamp: a session created during grace (or before a policy change) must
    # lose access when the grace window lapses, and a stamped
    # mfa_verified_at must never override it.
    live_state = await live_mfa_state(
        db,
        user,
        _settings(request),
        utcnow(),
        session_verified=session.mfa_verified_at is not None,
        fallback_started_at=session.created_at,
    )
    if live_state == "setup":
        if not _mfa_path_allowed(request.url.path, setup_required=True):
            raise AppError(
                "mfa_setup_required",
                "Set up multi-factor authentication to continue.",
                403,
            )
    elif live_state == "challenge" and not _mfa_path_allowed(
        request.url.path, setup_required=False
    ):
        # 401, not 403: the session is not authenticated yet, and the SPA
        # guard must send the browser back to the challenge page.
        raise AppError(
            "mfa_required",
            "Enter your authentication code to continue.",
            401,
        )
    return CurrentUser(user=user, session=session, session_token_hash=session.token_hash)


async def require_instance_admin(
    current: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """Gate for instance-wide administration."""
    if not current.user.is_instance_admin:
        raise forbidden()
    return current

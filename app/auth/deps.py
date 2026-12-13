"""Authentication dependencies: the real session-cookie lookup.

Replaces the Task 4 stub in place (app/api/deps.py re-exports this module).
The dependency_overrides[get_current_user] test seam is unaffected: tests
may still substitute a CurrentUser wholesale.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.errors import forbidden
from app.auth.sessions import SESSION_COOKIE, authenticate_session
from app.db import get_session
from app.errors import AppError
from app.models import Session, User


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """The authenticated caller, with the login session when there is one."""

    user: User
    session: Session | None = None


def _unauthorized() -> AppError:
    return AppError("unauthorized", "Authentication required.", 401)


async def get_current_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> CurrentUser:
    """Resolve the session cookie to a user (401 on any failure).

    Bearer API tokens are Task 12's seam: when an Authorization: Bearer
    header is present without a session cookie, this branch is where that
    verifier plugs in; until then it fails closed with the uniform 401.
    CSRF is enforced by middleware before this dependency runs.
    """
    authorization = request.headers.get("authorization", "")
    raw_session = request.cookies.get(SESSION_COOKIE)
    if not raw_session:
        # --- Task 12 seam: Bearer token verification goes here. ---
        _ = authorization
        raise _unauthorized()
    resolved = await authenticate_session(db, raw_session)
    if resolved is None:
        raise _unauthorized()
    session, user = resolved
    if user.is_disabled:
        raise AppError("account_disabled", "This account is disabled.", 401)
    return CurrentUser(user=user, session=session)


async def require_instance_admin(
    current: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    """Gate for instance-wide administration."""
    if not current.user.is_instance_admin:
        raise forbidden()
    return current

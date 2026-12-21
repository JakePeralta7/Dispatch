"""Session management: list/revoke own sessions, and admin-wide revocation.

Routes under ``/auth/sessions`` are session-only (API tokens are refused for
the prefix in app.auth.tokens): a bearer token must not be able to enumerate
or cut the browser sessions it was minted from. Instance admins get the
``/admin/users/{id}/sessions`` mirror, which the existing admin prefix rules
already keep token-free.

Revocation is idempotent: an already-revoked row is still "found" for its
owner (204) but never appears in the live list. Revoking the current session
also clears both auth cookies.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Caller, DbSession, InstanceAdminCaller
from app.auth.csrf import clear_csrf_cookie
from app.auth.mfa_policy import setup_required_for_row
from app.auth.sessions import (
    clear_session_cookie,
    live_sessions,
    revoke_session_by_id,
    revoke_user_sessions,
)
from app.config import Settings
from app.errors import not_found
from app.models import Session, User, utcnow
from app.schemas.common import Items
from app.schemas.security import SessionRead
from app.services import mfa as mfa_service
from app.services import security_audit

router = APIRouter(tags=["sessions"])


def _settings(request: Request) -> Settings:
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


async def _live_restricted(db: AsyncSession, user: User, settings: Settings, now: datetime) -> bool:
    """Effective setup restriction for display (read-only, no side effects)."""
    row = await mfa_service.get_row(db, user.id)
    return setup_required_for_row(row, user, settings, now)


def _read(row: Session, *, current_id: int | None, live_restricted: bool = False) -> SessionRead:
    return SessionRead(
        id=row.id,
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
        is_current=row.id == current_id,
        # The stored flag can be stale after a policy change; never claim
        # "MFA verified" for a session the live policy now restricts.
        mfa_verified=(
            row.mfa_verified_at is not None and not row.mfa_setup_required and not live_restricted
        ),
        ip_address=row.ip_address,
        user_agent=row.user_agent,
    )


def _clear_auth_cookies(response: Response, request: Request) -> None:
    clear_session_cookie(response, request)
    clear_csrf_cookie(response, request)


@router.get("/auth/sessions", response_model=Items[SessionRead])
async def list_own_sessions(current: Caller, db: DbSession, request: Request) -> Items[SessionRead]:
    """The caller's live sessions, newest first (current one flagged)."""
    current_id = current.session.id if current.session is not None else None
    rows = await live_sessions(db, current.user.id)
    restricted = await _live_restricted(db, current.user, _settings(request), utcnow())
    return Items(
        items=[_read(row, current_id=current_id, live_restricted=restricted) for row in rows]
    )


@router.delete("/auth/sessions/{session_id}", status_code=204)
async def revoke_own_session(
    session_id: int, current: Caller, db: DbSession, request: Request
) -> Response:
    """Revoke one of the caller's sessions (others' ids are 404)."""
    row = await revoke_session_by_id(db, user_id=current.user.id, session_id=session_id)
    if row is None:
        raise not_found("Session")
    is_current = current.session is not None and row.id == current.session.id
    await security_audit.record_security_event(
        db,
        security_audit.SESSION_REVOKE,
        "success",
        user_id=current.user.id,
        actor_id=current.user.id,
        request=request,
        detail={"session_id": row.id, "current": is_current},
    )
    await db.commit()
    response = Response(status_code=204)
    if is_current:
        _clear_auth_cookies(response, request)
    return response


@router.post("/auth/sessions/revoke-others", status_code=204)
async def revoke_other_sessions(current: Caller, db: DbSession, request: Request) -> Response:
    """Revoke every session of the caller except this one."""
    except_id = current.session.id if current.session is not None else None
    await revoke_user_sessions(db, current.user.id, except_session_id=except_id)
    await security_audit.record_security_event(
        db,
        security_audit.SESSION_REVOKE,
        "success",
        user_id=current.user.id,
        actor_id=current.user.id,
        request=request,
        detail={"scope": "others"},
    )
    await db.commit()
    return Response(status_code=204)


@router.post("/auth/sessions/revoke-all", status_code=204)
async def revoke_all_own_sessions(current: Caller, db: DbSession, request: Request) -> Response:
    """Revoke every session of the caller, including this one, and sign out."""
    await revoke_user_sessions(db, current.user.id)
    await security_audit.record_security_event(
        db,
        security_audit.SESSION_REVOKE_ALL,
        "success",
        user_id=current.user.id,
        actor_id=current.user.id,
        request=request,
    )
    await db.commit()
    response = Response(status_code=204)
    _clear_auth_cookies(response, request)
    return response


async def _admin_target(db: AsyncSession, user_id: int) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise not_found("User")
    return user


@router.get("/admin/users/{user_id}/sessions", response_model=Items[SessionRead])
async def admin_list_sessions(
    user_id: int, current: InstanceAdminCaller, db: DbSession, request: Request
) -> Items[SessionRead]:
    """Live sessions of any user (instance admin)."""
    target = await _admin_target(db, user_id)
    current_id = current.session.id if current.session is not None else None
    rows = await live_sessions(db, user_id)
    restricted = await _live_restricted(db, target, _settings(request), utcnow())
    return Items(
        items=[_read(row, current_id=current_id, live_restricted=restricted) for row in rows]
    )


@router.delete("/admin/users/{user_id}/sessions/{session_id}", status_code=204)
async def admin_revoke_session(
    user_id: int,
    session_id: int,
    current: InstanceAdminCaller,
    db: DbSession,
    request: Request,
) -> Response:
    """Revoke one session of another user (instance admin)."""
    await _admin_target(db, user_id)
    row = await revoke_session_by_id(db, user_id=user_id, session_id=session_id)
    if row is None:
        raise not_found("Session")
    is_current = current.session is not None and row.id == current.session.id
    await security_audit.record_security_event(
        db,
        security_audit.SESSION_REVOKE,
        "success",
        user_id=user_id,
        actor_id=current.user.id,
        request=request,
        detail={"session_id": row.id, "scope": "admin", "current": is_current},
    )
    await db.commit()
    response = Response(status_code=204)
    if is_current:
        _clear_auth_cookies(response, request)
    return response


@router.post("/admin/users/{user_id}/sessions/revoke-all", status_code=204)
async def admin_revoke_all_sessions(
    user_id: int, current: InstanceAdminCaller, db: DbSession, request: Request
) -> Response:
    """Revoke every session of another user (instance admin)."""
    await _admin_target(db, user_id)
    is_self = current.user.id == user_id
    await revoke_user_sessions(db, user_id)
    await security_audit.record_security_event(
        db,
        security_audit.SESSION_REVOKE_ALL,
        "success",
        user_id=user_id,
        actor_id=current.user.id,
        request=request,
        detail={"scope": "admin", "self": is_self},
    )
    await db.commit()
    response = Response(status_code=204)
    if is_self:
        # Revoking your own sessions through the admin mirror is still a
        # sign-out: stale cookies would bounce the SPA on the next request.
        _clear_auth_cookies(response, request)
    return response

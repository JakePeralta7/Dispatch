"""Server-side login sessions: opaque ids, sha256 at rest, sliding idle expiry."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.net import cookie_secure_for
from app.auth.protocols import RequestLike, ResponseLike
from app.config import Settings
from app.models import Session, User, utcnow

SESSION_COOKIE = "dispatch_session"
ABSOLUTE_EXPIRY = timedelta(days=7)
IDLE_EXPIRY = timedelta(hours=12)
# Throttle idle-refresh writes: at most one last_seen_at update per hour.
IDLE_REFRESH_INTERVAL = timedelta(hours=1)


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


async def create_session(db: AsyncSession, user: User) -> tuple[Session, str]:
    """Create a session row for *user*; returns (row, raw id for the cookie).

    The caller owns the transaction: flush here, commit by the caller.
    """
    now = utcnow()
    raw_token = secrets.token_urlsafe(32)
    row = Session(
        user_id=user.id,
        token_hash=hash_session_token(raw_token),
        last_seen_at=now,
        expires_at=now + ABSOLUTE_EXPIRY,
    )
    db.add(row)
    await db.flush()
    return row, raw_token


async def find_session(db: AsyncSession, raw_token: str) -> Session | None:
    token_hash = hash_session_token(raw_token)
    return await db.scalar(select(Session).where(Session.token_hash == token_hash))


async def authenticate_session(db: AsyncSession, raw_token: str) -> tuple[Session, User] | None:
    """Resolve a raw session id to (session, user), sliding idle expiry.

    Returns None for unknown, revoked, absolutely-expired, or idle-expired
    sessions. Disabled users are still returned so the caller can answer
    account_disabled distinctly; no sliding write happens for them.
    """
    row = await find_session(db, raw_token)
    if row is None:
        return None
    user = await db.get(User, row.user_id)
    if user is None:
        return None
    if user.is_disabled:
        return row, user
    now = utcnow()
    if row.revoked_at is not None:
        return None
    if now >= row.expires_at:
        return None
    if now - row.last_seen_at >= IDLE_EXPIRY:
        return None
    if now - row.last_seen_at >= IDLE_REFRESH_INTERVAL:
        row.last_seen_at = now
        await db.commit()
    return row, user


async def revoke_session(db: AsyncSession, row: Session) -> None:
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        await db.flush()


async def revoke_user_sessions(
    db: AsyncSession,
    user_id: int,
    *,
    except_session_id: int | None = None,
) -> None:
    """Revoke every live session of *user_id* except one (password changes)."""
    stmt = (
        update(Session)
        .where(Session.user_id == user_id, Session.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    if except_session_id is not None:
        stmt = stmt.where(Session.id != except_session_id)
    await db.execute(stmt)


def set_session_cookie(response: ResponseLike, request: RequestLike, raw_token: str) -> None:
    settings: Settings = getattr(request.app.state, "settings", None) or Settings()
    response.set_cookie(
        SESSION_COOKIE,
        raw_token,
        path="/",
        max_age=int(ABSOLUTE_EXPIRY.total_seconds()),
        httponly=True,
        secure=cookie_secure_for(request, settings),
        samesite="lax",
    )


def clear_session_cookie(response: ResponseLike, request: RequestLike) -> None:
    settings: Settings = getattr(request.app.state, "settings", None) or Settings()
    response.set_cookie(
        SESSION_COOKIE,
        "",
        path="/",
        max_age=0,
        httponly=True,
        secure=cookie_secure_for(request, settings),
        samesite="lax",
    )

"""Server-side login sessions: opaque ids, sha256 at rest, sliding idle expiry."""

from __future__ import annotations

from datetime import timedelta

from quoin_auth import hash_session_token, new_session_token
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.cookies import auth_cookie_args
from app.auth.protocols import RequestLike, ResponseLike
from app.models import Session, User, utcnow

SESSION_COOKIE = "dispatch_session"
ABSOLUTE_EXPIRY = timedelta(days=7)
IDLE_EXPIRY = timedelta(hours=12)
# Throttle idle-refresh writes: at most one last_seen_at update per hour.
IDLE_REFRESH_INTERVAL = timedelta(hours=1)


async def create_session(
    db: AsyncSession,
    user: User,
    *,
    mfa_verified: bool = True,
    mfa_setup_required: bool = False,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[Session, str]:
    """Create a session row for *user*; returns (row, raw id for the cookie).

    ``mfa_verified=False`` leaves ``mfa_verified_at`` NULL, marking the
    session as waiting for a second factor (only the challenge endpoints are
    reachable). ``mfa_setup_required`` additionally restricts it to MFA
    management after the enforcement grace window. The caller owns the
    transaction: flush here, commit by the caller.
    """
    now = utcnow()
    raw_token = new_session_token()
    row = Session(
        user_id=user.id,
        token_hash=hash_session_token(raw_token),
        last_seen_at=now,
        expires_at=now + ABSOLUTE_EXPIRY,
        mfa_verified_at=now if mfa_verified else None,
        mfa_setup_required=mfa_setup_required,
        ip_address=ip_address,
        user_agent=(user_agent or "")[:255] or None,
    )
    db.add(row)
    await db.flush()
    return row, raw_token


async def mark_mfa_verified(db: AsyncSession, row: Session) -> str:
    """Stamp the session as verified, rotate its id and return the raw id.

    Rotation is deliberate: a stolen pre-MFA cookie must not become a fully
    authenticated session when the legitimate user completes the challenge.
    The caller sets the new cookie on the response.
    """
    row.mfa_verified_at = utcnow()
    row.mfa_setup_required = False
    raw_token = new_session_token()
    row.token_hash = hash_session_token(raw_token)
    await db.flush()
    return raw_token


async def live_sessions(db: AsyncSession, user_id: int) -> list[Session]:
    """The user's unrevoked, unexpired sessions, newest first."""
    now = utcnow()
    stmt = (
        select(Session)
        .where(
            Session.user_id == user_id,
            Session.revoked_at.is_(None),
            Session.expires_at > now,
            # Idle-expired rows no longer authenticate (12 h), so the list
            # must not present them as live.
            Session.last_seen_at > now - IDLE_EXPIRY,
        )
        .order_by(Session.id.desc())
    )
    return list((await db.scalars(stmt)).all())


async def revoke_session_by_id(
    db: AsyncSession, *, user_id: int, session_id: int
) -> Session | None:
    """Revoke one session owned by *user_id*; None when it is not theirs."""
    row = await db.scalar(
        select(Session).where(Session.id == session_id, Session.user_id == user_id)
    )
    if row is None:
        return None
    await revoke_session(db, row)
    return row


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
    response.set_cookie(
        SESSION_COOKIE,
        raw_token,
        **auth_cookie_args(  # type: ignore[arg-type]
            request, max_age=int(ABSOLUTE_EXPIRY.total_seconds()), httponly=True
        ),
    )


def clear_session_cookie(response: ResponseLike, request: RequestLike) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        "",
        **auth_cookie_args(request, max_age=0, httponly=True),  # type: ignore[arg-type]
    )

"""MFA enforcement policy and the live restriction check.

Lives in the auth layer (models/config only, no service imports) because the
authentication dependency evaluates it on every request. The API/settings
layer and ``app.services.mfa`` reuse the same predicate, so login-time and
request-time decisions cannot drift.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, usable_settings_key
from app.models import User, UserMfa

ENFORCEMENT_OFF = "off"
ENFORCEMENT_ADMINS = "admins"
ENFORCEMENT_ALL = "all"
ENFORCEMENTS = (ENFORCEMENT_OFF, ENFORCEMENT_ADMINS, ENFORCEMENT_ALL)


def mfa_required_for(user: User, settings: Settings) -> bool:
    """Whether the enforcement policy covers *user*."""
    policy = settings.mfa_enforcement
    if policy == ENFORCEMENT_ADMINS:
        return bool(user.is_instance_admin)
    if policy == ENFORCEMENT_ALL:
        return True
    return False


def settings_key_usable(settings: Settings) -> bool:
    """Whether the bootstrap key can encrypt/decrypt MFA material."""
    return usable_settings_key(settings.settings_key)


async def _row(db: AsyncSession, user_id: int, *, for_update: bool = False) -> UserMfa | None:
    stmt = select(UserMfa).where(UserMfa.user_id == user_id)
    if for_update:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


def _past_grace(grace_started: datetime, settings: Settings, now: datetime) -> bool:
    return now >= grace_started + timedelta(days=max(settings.mfa_grace_days, 0))


def setup_required_for_row(
    row: UserMfa | None, user: User, settings: Settings, now: datetime
) -> bool:
    """Read-only effective setup restriction from an already-loaded row."""
    if not mfa_required_for(user, settings) or not settings_key_usable(settings):
        return False
    if row is None or row.enabled_at is not None or row.grace_started_at is None:
        return False
    return _past_grace(row.grace_started_at, settings, now)


MfaLiveState = Literal["ok", "setup", "challenge"]


async def live_mfa_state(
    db: AsyncSession,
    user: User,
    settings: Settings,
    now: datetime,
    *,
    session_verified: bool,
    fallback_started_at: datetime | None = None,
) -> MfaLiveState:
    """The effective state of an interactive session or token, per request.

    ``challenge`` means the account has MFA enabled but this session has not
    passed it; ``setup`` means the enforcement policy's grace window has
    lapsed and the account has no MFA. Evaluated live, so policy changes and
    grace expiry apply to sessions and tokens created earlier. Read-only:
    login persists the shared grace clock, and older callers fall back to the
    session/token creation time. When the settings key is unusable no setup
    restriction applies: enrollment would answer 409 and the only admin could
    never reach Settings again (M-3 availability guard).
    """
    row = await _row(db, user.id)
    if row is not None and row.enabled_at is not None:
        return "ok" if session_verified else "challenge"
    if not mfa_required_for(user, settings) or not settings_key_usable(settings):
        return "ok"
    started = row.grace_started_at if row is not None else None
    if started is None:
        started = fallback_started_at
    if started is None:
        return "ok"
    return "setup" if _past_grace(started, settings, now) else "ok"


async def live_setup_required(
    db: AsyncSession,
    user: User,
    settings: Settings,
    now: datetime,
    *,
    fallback_started_at: datetime | None = None,
) -> bool:
    """Whether the policy currently restricts *user* to MFA setup."""
    state = await live_mfa_state(
        db,
        user,
        settings,
        now,
        session_verified=True,
        fallback_started_at=fallback_started_at,
    )
    return state == "setup"

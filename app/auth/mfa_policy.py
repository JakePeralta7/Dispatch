"""MFA enforcement policy and the live restriction check.

Lives in the auth layer (models/config only, no service imports) because the
authentication dependency evaluates it on every request. The API/settings
layer and ``app.services.mfa`` reuse the same predicate, so login-time and
request-time decisions cannot drift.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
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
    """Whether the bootstrap key can encrypt/decrypt MFA material.

    Mirrors ``derive_fernet_key``'s only rejection (blank or < 32 chars)
    without importing the service layer into auth.
    """
    try:
        raw = settings.settings_key.get_secret_value().strip()
    except AttributeError:  # pragma: no cover - a hand-built Settings always has it
        return False
    return len(raw) >= 32


async def _row(db: AsyncSession, user_id: int, *, for_update: bool = False) -> UserMfa | None:
    stmt = select(UserMfa).where(UserMfa.user_id == user_id)
    if for_update:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def live_setup_required(
    db: AsyncSession,
    user: User,
    settings: Settings,
    now: datetime,
) -> bool:
    """Whether the policy currently restricts *user* to MFA setup.

    Evaluated per request, so a policy change or a lapsed grace window applies
    to sessions and API tokens created earlier too -- not just at login. The
    grace clock is persisted on first evaluation under the policy (one row per
    user, shared by every session/token). When the settings key is unusable the
    check deliberately does not restrict: enrollment would answer 409 and the
    only admin could never reach Settings again (M-3 availability guard).
    """
    if not mfa_required_for(user, settings):
        return False
    if not settings_key_usable(settings):
        return False
    row = await _row(db, user.id)
    if row is not None and row.enabled_at is not None:
        return False
    grace_started = row.grace_started_at if row is not None else None
    if grace_started is None:
        row = await _row(db, user.id, for_update=True)
        if row is None:
            row = UserMfa(user_id=user.id)
            db.add(row)
            await db.flush()
        if row.grace_started_at is None:
            row.grace_started_at = now
            await db.flush()
        grace_started = row.grace_started_at
        await db.commit()
    assert grace_started is not None
    return now >= grace_started + timedelta(days=max(settings.mfa_grace_days, 0))

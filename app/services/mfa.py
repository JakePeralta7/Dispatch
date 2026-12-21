"""MFA state: TOTP enrollment, challenges, recovery codes and enforcement.

Design notes:

* The TOTP secret is Fernet-encrypted with the bootstrap
  ``DISPATCH_SETTINGS_KEY`` before it touches the database; without that key
  enrollment fails closed (409 ``settings_key_missing``) instead of storing a
  plaintext secret.
* ``user_mfa.last_used_step`` is the replay guard: a verified code must map
  to a strictly newer time step, and recovery codes are single-use hashes.
* Enforcement is a runtime setting (``mfa_enforcement`` = off/admins/all)
  plus a grace window (``mfa_grace_days``). The grace clock starts on the
  first interactive login under the policy; inside the window the session is
  normal but flagged, after it the session is restricted to MFA management.
* API tokens are a separate credential and are not challenged for MFA; only
  interactive (cookie) sessions are.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import totp
from app.config import Settings
from app.errors import AppError, conflict
from app.models import MfaRecoveryCode, User, UserMfa, utcnow
from app.services.settings_crypto import (
    SettingsKeyMissingError,
    SettingsSecretDecryptError,
    decrypt_secret,
    derive_fernet_key,
    encrypt_secret,
)

RECOVERY_CODE_COUNT = 10
ENFORCEMENT_OFF = "off"
ENFORCEMENT_ADMINS = "admins"
ENFORCEMENT_ALL = "all"
ENFORCEMENTS = (ENFORCEMENT_OFF, ENFORCEMENT_ADMINS, ENFORCEMENT_ALL)

_RECOVERY_CODE_RE = re.compile(r"^[A-Z0-9]{10}$")


@dataclass(frozen=True, slots=True)
class LoginMfaDecision:
    """What an interactive login must do next."""

    challenge_required: bool = False
    setup_required: bool = False
    grace_expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class MfaState:
    """Sanitized status for the account UI (never carries the secret)."""

    enabled: bool
    required: bool
    setup_required: bool
    pending_challenge: bool
    grace_expires_at: datetime | None
    recovery_codes_remaining: int


def mfa_required_for(user: User, settings: Settings) -> bool:
    """Whether the enforcement policy covers *user*."""
    policy = settings.mfa_enforcement
    if policy == ENFORCEMENT_ADMINS:
        return bool(user.is_instance_admin)
    if policy == ENFORCEMENT_ALL:
        return True
    return False


def normalize_recovery_code(code: str) -> str:
    """Upper-case alphanumerics only (``abcde-fghij`` -> ``ABCDEFGHIJ``)."""
    return re.sub(r"[^A-Z0-9]", "", code.upper())


def _recovery_key(settings: Settings) -> bytes:
    """HMAC key for recovery-code hashes, derived from the settings key.

    A bare SHA-256 of a 40-bit code would be brute-forceable from a database
    dump; keying the hash with server-side key material means a stolen
    database alone cannot recover codes (the same key already protects the
    TOTP secret, so losing it is already a full MFA reset).
    """
    key = derive_fernet_key(settings.settings_key)
    if key is None:
        raise AppError(
            "settings_key_missing",
            "The settings encryption key is not configured, so MFA codes cannot be managed.",
            409,
        )
    return key


def hash_recovery_code(code: str, key: bytes) -> str:
    return hmac.new(key, normalize_recovery_code(code).encode("utf-8"), hashlib.sha256).hexdigest()


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    """Human-transcribable single-use codes (returned once, never stored)."""
    codes: list[str] = []
    for _ in range(count):
        raw = secrets.token_hex(5).upper()
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes


def is_enabled(row: UserMfa | None) -> bool:
    return row is not None and row.enabled_at is not None


async def get_row(db: AsyncSession, user_id: int, *, for_update: bool = False) -> UserMfa | None:
    stmt = select(UserMfa).where(UserMfa.user_id == user_id)
    if for_update:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def _ensure_row(db: AsyncSession, user_id: int) -> UserMfa:
    row = await get_row(db, user_id, for_update=True)
    if row is None:
        row = UserMfa(user_id=user_id)
        db.add(row)
        await db.flush()
    return row


async def recovery_codes_remaining(db: AsyncSession, user_id: int) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(MfaRecoveryCode)
        .where(
            MfaRecoveryCode.user_id == user_id,
            MfaRecoveryCode.used_at.is_(None),
        )
    )
    return int(count or 0)


def _decrypt_secret(row: UserMfa, settings: Settings) -> str:
    if not row.secret_ciphertext:
        raise conflict("mfa_not_enrolled", "MFA is not set up for this account.")
    try:
        return decrypt_secret(row.secret_ciphertext, settings.settings_key)
    except SettingsKeyMissingError:
        raise AppError(
            "settings_key_missing",
            "The settings encryption key is not configured, so MFA secrets cannot be read.",
            409,
        ) from None
    except SettingsSecretDecryptError:
        raise AppError(
            "mfa_secret_unreadable",
            "The stored MFA secret cannot be decrypted. An administrator must reset MFA.",
            409,
        ) from None


def _encrypt_secret(secret: str, settings: Settings) -> str:
    try:
        return encrypt_secret(secret, settings.settings_key)
    except SettingsKeyMissingError:
        raise AppError(
            "settings_key_missing",
            "The settings encryption key is not configured, so MFA cannot be enabled.",
            409,
        ) from None


async def grace_deadline(
    db: AsyncSession, user: User, settings: Settings, now: datetime
) -> datetime | None:
    """Start (once) and return the enforcement grace deadline.

    Only called on a successful interactive login, never on a GET.
    """
    if not mfa_required_for(user, settings):
        return None
    row = await _ensure_row(db, user.id)
    if row.grace_started_at is None:
        row.grace_started_at = now
        await db.flush()
    return row.grace_started_at + timedelta(days=max(settings.mfa_grace_days, 0))


async def login_decision(
    db: AsyncSession, user: User, settings: Settings, now: datetime
) -> LoginMfaDecision:
    """Decide challenge vs setup-required vs plain login for *user*."""
    row = await get_row(db, user.id)
    if is_enabled(row):
        return LoginMfaDecision(challenge_required=True)
    deadline = await grace_deadline(db, user, settings, now)
    if deadline is None:
        return LoginMfaDecision()
    return LoginMfaDecision(
        setup_required=now >= deadline,
        grace_expires_at=deadline,
    )


async def start_enrollment(db: AsyncSession, user: User, settings: Settings) -> tuple[str, str]:
    """Create/replace a pending TOTP secret; returns (secret, otpauth URI)."""
    row = await _ensure_row(db, user.id)
    if is_enabled(row):
        raise conflict(
            "mfa_already_enabled",
            "MFA is already enabled. Disable it first to enroll again.",
        )
    secret = totp.generate_secret()
    row.secret_ciphertext = _encrypt_secret(secret, settings)
    row.last_used_step = None
    await db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
    await db.flush()
    uri = totp.provisioning_uri(
        secret,
        account_name=user.username,
        issuer=settings.mfa_issuer or "Dispatch",
    )
    return secret, uri


async def verify_enrollment(
    db: AsyncSession, user: User, code: str, settings: Settings, now: datetime
) -> list[str]:
    """Verify a pending secret, enable MFA and return fresh recovery codes."""
    row = await get_row(db, user.id, for_update=True)
    if row is None or row.secret_ciphertext is None:
        raise conflict("mfa_not_enrolled", "Start MFA setup first.")
    if is_enabled(row):
        raise conflict("mfa_already_enabled", "MFA is already enabled.")
    secret = _decrypt_secret(row, settings)
    step = totp.verify(secret, code, now, last_used_step=None)
    if step is None:
        raise AppError("invalid_mfa_code", "That code is not valid. Try the next one.", 400)
    row.enabled_at = now
    row.last_used_step = step
    codes = await _replace_recovery_codes(db, user.id, settings)
    await db.flush()
    return codes


async def _replace_recovery_codes(db: AsyncSession, user_id: int, settings: Settings) -> list[str]:
    key = _recovery_key(settings)
    await db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user_id))
    codes = generate_recovery_codes()
    for code in codes:
        db.add(MfaRecoveryCode(user_id=user_id, code_hash=hash_recovery_code(code, key)))
    await db.flush()
    return codes


async def verify_challenge(
    db: AsyncSession, user: User, code: str, settings: Settings, now: datetime
) -> Literal["totp", "recovery"]:
    """Redeem a TOTP or recovery code; returns ``totp`` or ``recovery``.

    TOTP redemption advances ``last_used_step`` (replay protection) and
    recovery redemption stamps ``used_at`` (single use); both happen in the
    caller's transaction under a row lock.
    """
    row = await get_row(db, user.id, for_update=True)
    if row is None or not is_enabled(row):
        raise conflict("mfa_not_enabled", "MFA is not enabled for this account.")
    normalized = totp.normalize_code(code)
    if normalized.isdigit() and len(normalized) == totp.DIGITS:
        secret = _decrypt_secret(row, settings)
        step = totp.verify(secret, normalized, now, last_used_step=row.last_used_step)
        if step is None:
            raise AppError("invalid_mfa_code", "That code is not valid. Try the next one.", 400)
        row.last_used_step = step
        await db.flush()
        return "totp"
    normalized_code = normalize_recovery_code(code)
    if not _RECOVERY_CODE_RE.match(normalized_code):
        raise AppError("invalid_mfa_code", "That code is not valid. Try the next one.", 400)
    recovery = await db.scalar(
        select(MfaRecoveryCode)
        .where(
            MfaRecoveryCode.user_id == user.id,
            MfaRecoveryCode.code_hash
            == hash_recovery_code(normalized_code, _recovery_key(settings)),
            MfaRecoveryCode.used_at.is_(None),
        )
        .with_for_update()
    )
    if recovery is None:
        raise AppError("invalid_mfa_code", "That code is not valid. Try the next one.", 400)
    recovery.used_at = now
    await db.flush()
    return "recovery"


async def disable(db: AsyncSession, user_id: int, *, keep_grace: bool = False) -> bool:
    """Remove MFA and every recovery code; False when nothing was enrolled.

    ``keep_grace`` preserves the enforcement grace clock on the emptied row
    (self-service disable), so a user cannot restart the grace window by
    turning MFA off and on; an admin break-glass reset drops the row so the
    user gets a clean start.
    """
    row = await get_row(db, user_id, for_update=True)
    await db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user_id))
    if row is None:
        await db.flush()
        return False
    if keep_grace and row.grace_started_at is not None:
        row.secret_ciphertext = None
        row.enabled_at = None
        row.last_used_step = None
    else:
        await db.delete(row)
    await db.flush()
    return True


async def regenerate_recovery_codes(db: AsyncSession, user: User, settings: Settings) -> list[str]:
    """Replace every recovery code (old ones stop working immediately)."""
    row = await get_row(db, user.id, for_update=True)
    if row is None or not is_enabled(row):
        raise conflict("mfa_not_enabled", "MFA is not enabled for this account.")
    codes = await _replace_recovery_codes(db, user.id, settings)
    await db.flush()
    return codes


async def state(
    db: AsyncSession,
    user: User,
    settings: Settings,
    *,
    session_mfa_verified: bool,
    session_setup_required: bool,
    now: datetime | None = None,
) -> MfaState:
    """Sanitized status for /auth/mfa (no secret, no codes)."""
    moment = now if now is not None else utcnow()
    row = await get_row(db, user.id)
    enabled = is_enabled(row)
    required = mfa_required_for(user, settings)
    grace_expires_at: datetime | None = None
    if required and not enabled:
        started = row.grace_started_at if row is not None else None
        grace_expires_at = (started or moment) + timedelta(days=max(settings.mfa_grace_days, 0))
    return MfaState(
        enabled=enabled,
        required=required,
        setup_required=session_setup_required,
        pending_challenge=not session_mfa_verified and not session_setup_required,
        grace_expires_at=grace_expires_at,
        recovery_codes_remaining=(await recovery_codes_remaining(db, user.id) if enabled else 0),
    )

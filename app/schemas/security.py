"""MFA, session-management and security-audit API models.

Secrets are write-only or one-shot: enrollment returns the base32 secret and
otpauth URI exactly once, recovery codes exactly once, and reads expose only
booleans/counts. The audit models carry the already-redacted detail document.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.users import UserRead


class MfaStatusRead(BaseModel):
    """Sanitized MFA state for the signed-in session."""

    enabled: bool
    required: bool
    setup_required: bool
    pending_challenge: bool
    grace_expires_at: datetime | None = None
    recovery_codes_remaining: int


class MfaEnrollmentRead(BaseModel):
    """One-shot enrollment material (never persisted in plaintext)."""

    secret: str
    provisioning_uri: str


class MfaCodeConfirm(BaseModel):
    code: str = Field(min_length=1, max_length=64)


class MfaEnrollmentResult(BaseModel):
    """Enrollment completed; recovery codes are shown once."""

    enabled: bool
    recovery_codes: list[str]


class MfaChallengeResult(BaseModel):
    """A completed second-factor challenge."""

    user: UserRead
    method: Literal["totp", "recovery"]
    recovery_codes_remaining: int


class MfaDisableRequest(BaseModel):
    """Re-authenticate before turning MFA off.

    Password accounts send the password; SSO-only accounts (no password)
    send only a current TOTP/recovery code.
    """

    password: str = Field(default="", max_length=1024)
    code: str = Field(min_length=1, max_length=64)


class MfaPasswordConfirm(BaseModel):
    """Re-auth for recovery-code regeneration.

    Password accounts prove the password; SSO-only accounts (no password)
    prove a current TOTP or recovery code instead.
    """

    password: str = Field(default="", max_length=1024)
    code: str | None = Field(default=None, max_length=64)


class RecoveryCodesRead(BaseModel):
    recovery_codes: list[str]


class SessionRead(BaseModel):
    """One server-side session in the self/admin list (never the token)."""

    id: int
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    is_current: bool
    mfa_verified: bool
    ip_address: str | None = None
    user_agent: str | None = None


class SecurityEventRead(BaseModel):
    """One redacted security audit row."""

    id: int
    created_at: datetime
    event_type: str
    outcome: str
    user_id: int | None = None
    actor_id: int | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
    detail: dict[str, object]


class SecurityEventPage(BaseModel):
    """Newest-first page; ``next_before_id`` is the cursor for the next page."""

    items: list[SecurityEventRead]
    next_before_id: int | None = None

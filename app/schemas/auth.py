"""Session-auth models (login, CSRF, password change)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, StringConstraints

from app.schemas.common import PasswordValue
from app.schemas.users import UserRead


class CsrfRead(BaseModel):
    csrf_token: str


class OidcConfigRead(BaseModel):
    """Public single-sign-on probe for the login page (no sensitive data)."""

    enabled: bool


class LoginCreate(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    password: PasswordValue


class ChangePasswordCreate(BaseModel):
    current_password: PasswordValue
    new_password: PasswordValue


class LoginRead(BaseModel):
    """Login outcome: a full user, or the next MFA step.

    ``mfa_required`` means the session exists but waits for a TOTP/recovery
    challenge. ``mfa_setup_required`` means the enforcement policy's grace
    window has passed and the session may only manage MFA. ``user`` is
    omitted while a challenge is pending so the client cannot mistake the
    half-authenticated session for a signed-in one.
    """

    user: UserRead | None = None
    mfa_required: bool = False
    mfa_setup_required: bool = False
    mfa_grace_expires_at: datetime | None = None

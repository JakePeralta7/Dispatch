"""Password reset, invitation and account email-token API models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class ActionStatus(BaseModel):
    """Uniform, non-enumerating outcome of an email action."""

    status: str


class PasswordResetRequest(BaseModel):
    """Username or email; the response never reveals which one exists."""

    username_or_email: str = Field(min_length=1, max_length=320)


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=1024)


class InvitationAccept(BaseModel):
    token: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=1024)


class InvitationSendResult(BaseModel):
    """Admin feedback for a queued invitation email."""

    sent: bool
    expires_at: datetime

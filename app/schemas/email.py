"""Admin email/outbox API models (never carries SMTP secrets)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.vocabularies import EmailOutboxStatus


class EmailTestCreate(BaseModel):
    """Optional recipient; defaults to the calling admin's own address."""

    to_address: str | None = Field(default=None, max_length=320)


class EmailTestResult(BaseModel):
    sent: bool
    to_address: str


class EmailOutboxRead(BaseModel):
    """One outbox row; rendered bodies are omitted from list views."""

    id: int
    user_id: int | None
    to_address: str
    subject: str
    template_key: str
    template_version: int
    status: EmailOutboxStatus
    attempts: int
    max_attempts: int
    next_attempt_at: datetime
    last_error: str | None
    sent_at: datetime | None
    idempotency_key: str | None
    created_at: datetime
    updated_at: datetime


class EmailStatusRead(BaseModel):
    """Transport configuration booleans plus bounded outbox counts."""

    enabled: bool
    configured: bool
    from_address: str
    pending: int
    failed: int
    dead_letter: int
    sent: int
    cancelled: int

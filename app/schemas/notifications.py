"""Notification preference, mute and unsubscribe API models."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator

from app.vocabularies import DigestCadence


class NotificationPreferenceRead(BaseModel):
    """Effective routing settings plus their optimistic version."""

    in_app_enabled: bool
    email_enabled: bool
    digest_cadence: DigestCadence
    digest_hour: int
    timezone: str
    version: int


class NotificationPreferenceUpdate(BaseModel):
    """Versioned partial update; omitted fields are unchanged."""

    expected_version: int = Field(ge=1)
    in_app_enabled: bool | None = None
    email_enabled: bool | None = None
    digest_cadence: DigestCadence | None = None
    digest_hour: int | None = Field(default=None, ge=0, le=23)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return value
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError, ValueError:
            raise ValueError("must be an IANA timezone name such as Europe/Berlin") from None
        return value


class NotificationMuteCreate(BaseModel):
    """Mute exactly one project or task."""

    project_id: int | None = Field(default=None, ge=1)
    task_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _exactly_one_target(self) -> NotificationMuteCreate:
        if (self.project_id is None) == (self.task_id is None):
            raise ValueError("provide exactly one of project_id or task_id")
        return self


class NotificationMuteRead(BaseModel):
    """A mute with joined display names (deleted targets cascade away)."""

    id: int
    project_id: int | None
    project_name: str | None
    task_id: int | None
    task_key: str | None
    task_title: str | None
    created_at: datetime


class UnsubscribeTokenRead(BaseModel):
    """A freshly minted unsubscribe bearer token (shown once)."""

    token: str


class UnsubscribeCreate(BaseModel):
    """Footer token presented by the public unsubscribe page."""

    token: str = Field(min_length=1, max_length=200)


class UnsubscribeResult(BaseModel):
    """Idempotent result; an unknown token is simply not unsubscribed."""

    unsubscribed: bool


class InboxUnreadCount(BaseModel):
    """Unread derived-inbox entries for the nav badge."""

    unread: int

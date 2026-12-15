"""API-token models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models import ApiToken, utcnow
from app.schemas.common import Name100
from app.schemas.token_reminders import rotation_reminder


class ApiTokenCreate(BaseModel):
    name: Name100
    scopes: list[str] | None = None
    # Optional expiry (D9): omitted/None means the token never expires.
    # The expires_at column and its validity rule predate this field;
    # accepting it at creation makes the expiring_soon reminder reachable
    # through the public API. Existing request shapes stay valid.
    expires_at: datetime | None = None

    @field_validator("expires_at")
    @classmethod
    def _validate_expires_at(cls, value: datetime | None) -> datetime | None:
        # Boundary semantics are explicit (fix round 1): an expiry must be
        # timezone-aware (its instant is never guessed from DB session
        # timezone) and strictly in the future (no born-expired tokens).
        # None stays valid: the token never expires.
        if value is None:
            return value
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("expires_at must include a timezone offset")
        if value <= utcnow():
            raise ValueError("expires_at must be in the future")
        return value


class ApiTokenRead(BaseModel):
    id: int
    name: str
    scopes: list[str]
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None
    # D9 rotation reminders (additive, reminder-only): computed on every
    # read from created_at/expires_at; they never affect validity.
    age_days: int = 0
    days_until_expiry: int | None = None
    rotation_due: bool = False
    rotation_reasons: list[str] = Field(default_factory=list)


class ApiTokenCreatedRead(ApiTokenRead):
    """Creation response: the plaintext ``token`` appears here exactly once."""

    token: str


def api_token_read(row: ApiToken) -> ApiTokenRead:
    reminder = rotation_reminder(row.created_at, row.expires_at, utcnow())
    return ApiTokenRead(
        id=row.id,
        name=row.name,
        scopes=list(row.scopes),
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_used_at=row.last_used_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        age_days=reminder.age_days,
        days_until_expiry=reminder.days_until_expiry,
        rotation_due=reminder.rotation_due,
        rotation_reasons=list(reminder.reasons),
    )

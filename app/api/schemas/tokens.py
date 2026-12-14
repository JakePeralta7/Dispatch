"""API-token models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.api.schemas.common import Name100
from app.models import ApiToken


class ApiTokenCreate(BaseModel):
    name: Name100
    scopes: list[str] | None = None


class ApiTokenRead(BaseModel):
    id: int
    name: str
    scopes: list[str]
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None


class ApiTokenCreatedRead(ApiTokenRead):
    """Creation response: the plaintext ``token`` appears here exactly once."""

    token: str


def api_token_read(row: ApiToken) -> ApiTokenRead:
    return ApiTokenRead(
        id=row.id,
        name=row.name,
        scopes=list(row.scopes),
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_used_at=row.last_used_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
    )

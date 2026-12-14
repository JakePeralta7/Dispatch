"""Saved-filter models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.api.schemas.common import Name100
from app.models import SavedFilter

# Criteria shape (validated server-side in app/api/saved_filters.py):
# {status_ids[], status_category, assignee_id|"me", project_ids[], tag_ids[],
#  due, q}. Saved filters are stored queries: clients replay criteria
# against the existing list endpoints; there is no execution endpoint.


class SavedFilterCreate(BaseModel):
    name: Name100
    project_id: int | None = None
    criteria: dict[str, object]


class SavedFilterPatch(BaseModel):
    name: Name100 | None = None
    project_id: int | None = None
    criteria: dict[str, object] | None = None


class SavedFilterRead(BaseModel):
    id: int
    name: str
    project_id: int | None
    criteria: dict[str, object]
    created_at: datetime
    updated_at: datetime


def saved_filter_read(row: SavedFilter) -> SavedFilterRead:
    return SavedFilterRead(
        id=row.id,
        name=row.name,
        project_id=row.project_id,
        criteria=dict(row.criteria),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )

"""Task-status models and the status summary embedded in task payloads."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, cast

from pydantic import BaseModel, Field, StringConstraints

from app.api.schemas.common import Name100, StatusCategory
from app.models import TaskStatus


class StatusCreate(BaseModel):
    name: Name100
    category: StatusCategory
    color: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None
    wip_limit: Annotated[int, Field(ge=0)] | None = None
    is_default: bool = False


class StatusPatch(BaseModel):
    name: Name100 | None = None
    category: StatusCategory | None = None
    color: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None
    wip_limit: Annotated[int, Field(ge=0)] | None = None
    is_default: bool | None = None
    # Positioning uses stable status ids; omitted means "leave in place".
    # Explicit ``null`` moves to the head (``after_status_id``) or tail
    # (``before_status_id``). Supplying both ids places the status between them.
    after_status_id: int | None = None
    before_status_id: int | None = None


class StatusRead(BaseModel):
    id: int
    project_id: int
    name: str
    color: str | None
    position_key: str
    category: StatusCategory
    wip_limit: int | None
    is_default: bool
    created_at: datetime
    updated_at: datetime


class StatusSummary(BaseModel):
    id: int
    name: str
    color: str | None
    position_key: str
    category: StatusCategory
    wip_limit: int | None
    is_default: bool


def status_read(status: TaskStatus) -> StatusRead:
    return StatusRead(
        id=status.id,
        project_id=status.project_id,
        name=status.name,
        color=status.color,
        position_key=status.position_key,
        category=cast(StatusCategory, status.category),
        wip_limit=status.wip_limit,
        is_default=status.is_default,
        created_at=status.created_at,
        updated_at=status.updated_at,
    )


def status_summary(status: TaskStatus) -> StatusSummary:
    return StatusSummary(
        id=status.id,
        name=status.name,
        color=status.color,
        position_key=status.position_key,
        category=cast(StatusCategory, status.category),
        wip_limit=status.wip_limit,
        is_default=status.is_default,
    )

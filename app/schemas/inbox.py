"""Inbox models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.schemas.users import UserRef


class InboxEntryRead(BaseModel):
    id: int
    workspace_id: int | None
    project_id: int
    project_name: str
    project_key: str
    #: Task fields are null for project-scoped entries (status updates).
    task_id: int | None
    task_key: str | None
    task_title: str | None
    #: Set for status-update entries; the durable notification supplies the
    #: human title and the deep link.
    status_update_id: int | None = None
    notification_title: str | None = None
    url_path: str | None = None
    actor_id: int | None
    actor: UserRef | None
    verb: str
    changes: dict[str, object] | None
    is_read: bool
    created_at: datetime


class InboxMarkRead(BaseModel):
    activity_ids: list[int]


class InboxMarkResult(BaseModel):
    marked: int

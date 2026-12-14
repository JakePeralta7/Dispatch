"""Inbox models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.api.schemas.users import UserRef


class InboxEntryRead(BaseModel):
    id: int
    workspace_id: int | None
    project_id: int
    project_name: str
    project_key: str
    task_id: int
    task_key: str
    task_title: str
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

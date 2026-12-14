"""Project export models (JSON export and its CSV source rows)."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel

from app.api.schemas.boards import BoardRead
from app.api.schemas.projects import ProjectRead
from app.api.schemas.statuses import StatusRead, StatusSummary
from app.api.schemas.tasks import RelationRead, TagRead, TaskPriority


class ExportAttachmentRead(BaseModel):
    id: int
    task_id: int
    comment_id: int | None
    uploaded_by: int
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    download_available: bool
    created_at: datetime
    updated_at: datetime


class ExportTaskRead(BaseModel):
    id: int
    key: str
    task_number: int
    project_id: int
    workspace_id: int
    board_id: int | None
    parent_task_id: int | None
    title: str
    description_json: dict[str, object] | None
    description_text: str
    priority: TaskPriority
    status: StatusSummary
    status_id: int
    assignee_id: int | None
    creator_id: int
    due_date: date | None
    start_date: date | None
    estimate: int | None
    completed_at: datetime | None
    position_key: str
    version: int
    custom_fields: dict[str, object] | None
    attachment_count: int
    tags: list[TagRead]
    watcher_ids: list[int]
    relations: list[RelationRead]
    attachments: list[ExportAttachmentRead]
    created_at: datetime
    updated_at: datetime


class ExportCommentRead(BaseModel):
    id: int
    task_id: int
    author_id: int
    body_json: dict[str, object] | None
    body_text: str
    edited_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProjectExportRead(BaseModel):
    project: ProjectRead
    statuses: list[StatusRead]
    boards: list[BoardRead]
    tasks: list[ExportTaskRead]
    comments: list[ExportCommentRead]

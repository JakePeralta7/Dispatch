"""External-sharing API models: share-link management and public views.

Management models never carry the token after creation (only its prefix and
metadata); the public models are the sanitized projection an anonymous
visitor sees -- no internal ids, comments, attachments, custom fields,
emails or usernames.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints, field_validator

from app.schemas.common import Name150

ShareScope = Literal["project", "board", "task"]

#: Optional link password: long enough to matter, short enough to bound Argon2.
SharePassword = Annotated[str, StringConstraints(min_length=8, max_length=128)]


class ShareLinkCreate(BaseModel):
    """Create one read-only link; the target fields must match ``scope``."""

    scope: ShareScope
    board_id: int | None = None
    task_id: int | None = None
    label: Name150 | None = None
    expires_at: datetime | None = None
    password: SharePassword | None = None

    @field_validator("expires_at")
    @classmethod
    def _expires_at_is_utc(cls, value: datetime | None) -> datetime | None:
        """Normalize to UTC: a naive timestamp is UTC, never the DB session zone."""
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class ShareLinkRead(BaseModel):
    """Share-link metadata (never the token or its hash)."""

    id: int
    workspace_id: int
    project_id: int
    scope: ShareScope
    board_id: int | None
    task_id: int | None
    label: str | None
    token_prefix: str
    has_password: bool
    expires_at: datetime | None
    revoked_at: datetime | None
    is_expired: bool
    created_by_id: int | None
    last_used_at: datetime | None
    access_count: int
    created_at: datetime
    updated_at: datetime


class ShareLinkCreated(ShareLinkRead):
    """Creation response: the plaintext capability is shown exactly once."""

    token: str
    public_path: str


class ShareUnlockRequest(BaseModel):
    """Password presented for a protected link."""

    password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class ShareUnlockRead(BaseModel):
    """Short-lived proof of a successful password check for one link."""

    unlock_token: str
    expires_at: datetime


# --- public read-only views -------------------------------------------------


class PublicProjectInfo(BaseModel):
    name: str
    key: str
    description: str | None


class PublicBoardInfo(BaseModel):
    name: str


class PublicStatusInfo(BaseModel):
    name: str
    category: str


class PublicTaskSummary(BaseModel):
    """One task row as shown in a public project/board listing."""

    key: str
    title: str
    status: str
    status_category: str
    priority: str
    due_date: date | None
    assignee: str | None
    is_completed: bool
    updated_at: datetime


class PublicTaskDetail(BaseModel):
    """One task as shown through a task-scoped link."""

    key: str
    title: str
    description_text: str | None
    status: str
    status_category: str
    priority: str
    due_date: date | None
    assignee: str | None
    is_completed: bool
    created_at: datetime
    updated_at: datetime
    subtasks: list[PublicTaskSummary]


class PublicShareRead(BaseModel):
    """Everything one public link may reveal, and nothing else.

    ``scope`` selects which section is populated: ``project`` fills
    ``tasks``, ``board`` fills ``board`` + ``statuses`` + ``tasks``,
    ``task`` fills ``task``.
    """

    scope: ShareScope
    project: PublicProjectInfo
    board: PublicBoardInfo | None = None
    statuses: list[PublicStatusInfo] = []
    tasks: list[PublicTaskSummary] = []
    task: PublicTaskDetail | None = None
    truncated: bool = False


__all__ = [
    "PublicBoardInfo",
    "PublicProjectInfo",
    "PublicShareRead",
    "PublicStatusInfo",
    "PublicTaskDetail",
    "PublicTaskSummary",
    "ShareLinkCreate",
    "ShareLinkCreated",
    "ShareLinkRead",
    "SharePassword",
    "ShareScope",
    "ShareUnlockRead",
    "ShareUnlockRequest",
]

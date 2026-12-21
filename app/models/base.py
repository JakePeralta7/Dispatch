"""Shared ORM building blocks: timestamps, soft delete, enum-string domains.

PostgreSQL 18 is the only database, so JSON columns use ``JSONB`` directly and
enum-like domains are ``String`` columns guarded by named ``CHECK`` constraints
(this task is the naming authority for the tables Tasks 4-13 build on).

Every table carries ``created_at``/``updated_at`` (timestamptz, UTC); the
mutable entities that need it carry ``deleted_at``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import DateTime, func
from sqlalchemy.orm import Mapped, mapped_column

from app.vocabularies import (
    RECURRENCE_FREQUENCIES,
    REMINDER_KINDS,
    SCHEDULER_JOB_STATUSES,
    TASK_CATEGORIES,
    TASK_PRIORITIES,
)

__all__ = [
    "API_TOKEN_SCOPES",
    "PROJECT_ROLES",
    "RECURRENCE_FREQUENCIES",
    "REMINDER_KINDS",
    "SCHEDULER_JOB_STATUSES",
    "SoftDeleteMixin",
    "TASK_CATEGORIES",
    "TASK_PRIORITIES",
    "TASK_RELATIONS",
    "TimestampMixin",
    "WORKSPACE_ROLES",
    "enum_check",
    "utcnow",
]

# Enum-string domains checked by CHECK constraints; later tasks reuse these
# tuples for request validation so the database and API cannot drift.
# Workspace membership keeps the four ranked roles plus the project-scoped
# "guest" (E19): a guest ranks below viewer at the workspace and sees only the
# projects they were explicitly granted.
WORKSPACE_ROLES = ("owner", "admin", "member", "viewer", "guest")
# Project membership adds "commenter" (E19): read plus comment, no task writes.
# Guest grants use only viewer (read-only) or commenter (comment access).
PROJECT_ROLES = ("owner", "admin", "member", "commenter", "viewer")
TASK_RELATIONS = ("blocks", "related")
API_TOKEN_SCOPES = ("read", "write")


def enum_check(column: str, values: Sequence[str]) -> str:
    """SQL for a CHECK limit: *column* must be one of *values*."""
    allowed = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({allowed})"


def utcnow() -> datetime:
    """Timezone-aware UTC now; every DateTime column is ``timezone=True``."""
    return datetime.now(UTC)


class TimestampMixin:
    """``created_at``/``updated_at`` for every table (UTC timestamptz)."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
        nullable=False,
    )


class SoftDeleteMixin:
    """``deleted_at`` for rows hidden by the shared query-scope convention."""

    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

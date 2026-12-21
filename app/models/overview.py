"""Project overview content: brief, resource links and status updates.

The overview is a per-project content row (brief editor JSON plus derived
text and key facts) kept separate from the project itself so reads of the
project header stay cheap. Resources are ordered with the shared fractional
ordering keys. Status updates are append-style history rows with a version
counter; their discussion reuses the task comment table through the
nullable ``status_update_id`` target (see app.models.content.Comment).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check
from app.vocabularies import PROJECT_STATUS_STATES


class ProjectOverview(TimestampMixin, Base):
    """A project's overview content: rich-text brief, key facts, version.

    ``brief_json`` is the Lexical source of truth and ``brief_text`` the
    server-derived plain text (app.editor_text); the API never trusts a
    client-sent text. ``key_facts`` is a validated list of
    ``{"label": str, "value": str}`` objects. A missing row means an empty
    overview (created on first write); ``version`` is the optimistic
    concurrency token for PATCH.
    """

    __tablename__ = "project_overview"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), primary_key=True
    )
    brief_json: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    brief_text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    key_facts: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (CheckConstraint("version >= 1", name="version_positive"),)


class ProjectResource(TimestampMixin, Base):
    """An external resource link shown on the project overview.

    ``url`` is validated as an absolute http(s) URL by the service before it
    is stored; the column length is the hard bound. ``position_key`` orders
    the list fractionally so a reorder rewrites only the moved rows.
    """

    __tablename__ = "project_resource"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(150), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    position_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))

    __table_args__ = (Index("ix_project_resource_project_id", "project_id"),)


class ProjectStatusUpdate(TimestampMixin, Base):
    """One project status update: state, title, rich-text body and history.

    ``state`` is the project health vocabulary; the latest live row is the
    project's health chip. ``body_json``/``body_text`` follow the same
    editor contract as comments and task descriptions. ``version`` guards
    edits; ``edited_at`` is stamped on every successful edit so the history
    can show it.
    """

    __tablename__ = "project_status_update"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    author_id: Mapped[int] = mapped_column(ForeignKey("user.id"), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body_json: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    body_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        CheckConstraint(enum_check("state", PROJECT_STATUS_STATES), name="state"),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("ix_project_status_update_project_id", "project_id", "id"),
    )

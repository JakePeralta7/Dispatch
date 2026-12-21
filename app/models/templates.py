"""Template domain: workspace project/task template libraries and the
instantiation idempotency ledger.

A ProjectTemplate stores a versioned JSON snapshot of one project (statuses,
boards, custom-field definitions and enablement, tasks with relative date
offsets, subtags, tags and relations). A TaskTemplate stores a reusable task
definition (default fields, subtasks, custom-field values, tags).

TemplateInstantiation is the Idempotency-Key ledger for instantiate
endpoints, mirroring task_idempotency: keys are stored only as SHA-256 and
the stored response body is replayed for a retry with the same key and
fingerprint.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, utcnow


class ProjectTemplate(TimestampMixin, Base):
    """A workspace-scoped, versioned snapshot of a project."""

    __tablename__ = "project_template"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    #: The project this snapshot was taken from; template visibility follows
    #: this project's membership (project-private 404 semantics).
    source_project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    #: The ProjectTemplateSnapshot document (app.schemas.templates).
    snapshot: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    is_archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))

    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_project_template_workspace_name"),
        Index("ix_project_template_source_project_id", "source_project_id"),
    )


class TaskTemplate(TimestampMixin, Base):
    """A reusable task definition in the workspace library."""

    __tablename__ = "task_template"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description_json: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    priority: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )
    estimate: Mapped[int | None] = mapped_column(Integer)
    status_name: Mapped[str | None] = mapped_column(String(100))
    #: {field name: value} -- resolved against the target project's enabled fields.
    custom_fields: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    #: Tag names resolved (or created) in the target workspace on instantiate.
    tag_names: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    #: [{title, priority, description_json, estimate}] subtask definitions.
    subtasks: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False, default=list)
    is_archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))

    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_task_template_workspace_name"),
    )


class TemplateInstantiation(Base):
    """A stored instantiate outcome keyed by hashed scope + Idempotency-Key.

    project_id/task_id are plain integers with deliberately no foreign key:
    deleting the created entity must not delete the ledger row and resurrect
    a duplicate on replay. A claimed row carries response_status 0 (no real
    HTTP status) until its transaction commits.
    """

    __tablename__ = "template_instantiation"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    project_id: Mapped[int | None] = mapped_column(Integer)
    task_id: Mapped[int | None] = mapped_column(Integer)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("scope_hash", "key_hash", name="uq_template_instantiation_scope_key"),
    )

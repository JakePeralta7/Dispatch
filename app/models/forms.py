"""Form/intake domain: project forms, builder fields and submissions.

A Form is a project-scoped intake definition: a named set of question fields
(title, description and enabled project custom fields) plus task defaults
(priority, assignee, tags, due offset) and an optional public link. The public
link is a capability: only the SHA-256 of its token is stored, and the
plaintext is returned once on create/regenerate. FormField rows are ordered by
fractional position keys; a custom-field question points at the workspace
definition so values validate exactly like ordinary task writes.
FormSubmission is the immutable intake history: one row per accepted (or
honeypot-flagged) submission, linked to the task it created.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check, utcnow

#: Question kinds a form field can carry. Built-in questions map to task
#: columns; custom_field questions map to one enabled project field.
FORM_FIELD_KINDS = ("title", "description", "custom_field")
#: Where a submission came from: the tokenized public link or a signed-in member.
FORM_SUBMISSION_SOURCES = ("public", "internal")
#: Accepted submissions created a task; spam ones tripped the honeypot.
FORM_SUBMISSION_STATUSES = ("accepted", "spam")


class Form(TimestampMixin, Base):
    """One project intake form with defaults and an optional public token."""

    __tablename__ = "form"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    #: SHA-256 hex of the public capability token; NULL means no public link.
    public_token_hash: Mapped[str | None] = mapped_column(String(64))
    #: First characters of the live token for display (never enough to use it).
    public_token_prefix: Mapped[str | None] = mapped_column(String(16))
    token_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Last successful public read/submit, coalesced to one write a minute;
    #: NULL means the link was never used (architecture 5.1 metadata).
    public_token_last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submission_limit: Mapped[int | None] = mapped_column(Integer)
    submission_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    confirmation_message: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="Thanks! Your request was received.",
        server_default="Thanks! Your request was received.",
    )
    #: Optional post-submit redirect; only http(s) URLs are accepted.
    redirect_url: Mapped[str | None] = mapped_column(String(500))
    # --- task defaults applied to every submission ---
    default_title: Mapped[str | None] = mapped_column(String(500))
    default_description: Mapped[str | None] = mapped_column(Text)
    default_priority: Mapped[str] = mapped_column(
        String(16), nullable=False, default="none", server_default="none"
    )
    default_assignee_id: Mapped[int | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL")
    )
    #: Tag ids in the project's workspace; applied to the created task.
    default_tag_ids: Mapped[list[int]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    #: Due date offset in days from the submission date; NULL means no due date.
    default_due_days: Mapped[int | None] = mapped_column(Integer)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))

    __table_args__ = (
        UniqueConstraint("public_token_hash", name="uq_form_public_token_hash"),
        CheckConstraint(
            "submission_limit IS NULL OR submission_limit > 0", name="submission_limit_positive"
        ),
        CheckConstraint(
            "default_due_days IS NULL OR (default_due_days >= 0 AND default_due_days <= 3650)",
            name="default_due_days_range",
        ),
        Index("ix_form_project_id", "project_id"),
        Index("ix_form_expires_at", "expires_at"),
    )


class FormField(TimestampMixin, Base):
    """One ordered builder field: a built-in question or a custom-field one."""

    __tablename__ = "form_field"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(ForeignKey("form.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    custom_field_id: Mapped[int | None] = mapped_column(
        ForeignKey("custom_field.id", ondelete="CASCADE")
    )
    label: Mapped[str] = mapped_column(String(150), nullable=False)
    help_text: Mapped[str | None] = mapped_column(Text)
    is_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    position_key: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        CheckConstraint(enum_check("kind", FORM_FIELD_KINDS), name="kind"),
        CheckConstraint(
            "(kind = 'custom_field') = (custom_field_id IS NOT NULL)",
            name="custom_field_kind_matches_id",
        ),
        # One question per custom field and at most one title/description
        # question per form; the service keeps the same rules with 422s.
        Index(
            "uq_form_field_custom_field",
            "form_id",
            "custom_field_id",
            unique=True,
            postgresql_where=text("custom_field_id IS NOT NULL"),
        ),
        Index(
            "uq_form_field_builtin_kind",
            "form_id",
            "kind",
            unique=True,
            postgresql_where=text("custom_field_id IS NULL"),
        ),
        Index("ix_form_field_form_id", "form_id"),
        Index("ix_form_field_custom_field_id", "custom_field_id"),
    )


class FormSubmission(Base):
    """One intake attempt: the stored answers and the task it created.

    Immutable history: no updated_at, no soft delete. task_id is SET NULL when
    a task is hard-deleted so the submission record survives; the API still
    reports the link while the task is soft-deleted (normal task lookup rules
    then hide it from unauthorized readers).
    """

    __tablename__ = "form_submission"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    form_id: Mapped[int] = mapped_column(ForeignKey("form.id", ondelete="CASCADE"), nullable=False)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="accepted", server_default="accepted"
    )
    #: Validated answers keyed by form-field id (plus resolved custom-field ids).
    values: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    submitted_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(enum_check("source", FORM_SUBMISSION_SOURCES), name="source"),
        CheckConstraint(enum_check("status", FORM_SUBMISSION_STATUSES), name="status"),
        Index("ix_form_submission_form_id_id", "form_id", "id"),
        Index("ix_form_submission_task_id", "task_id"),
    )

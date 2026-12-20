"""Custom-field domain: workspace definitions, project enablement, task values.

A CustomField is a workspace-level definition (name, type, options).
A project opts in through ProjectCustomField (required flag, default
value, display order). Values live one row per (task, field) in
TaskCustomFieldValue: the canonical JSON value plus typed projection
columns so filtering, sorting and grouping are ordinary indexed SQL instead
of JSONB path scans.

Task.custom_fields (the pre-existing opaque JSONB object) is kept for
backward compatibility; defined fields mirror their rendered value into it.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check
from app.vocabularies import CUSTOM_FIELD_TYPES


class CustomField(TimestampMixin, Base):
    """A workspace-level custom-field definition shared by its projects."""

    __tablename__ = "custom_field"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    field_type: Mapped[str] = mapped_column(String(20), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    #: For select types: [{"id", "label", "color"}]; empty otherwise.
    options: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    is_archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    __table_args__ = (
        UniqueConstraint("workspace_id", "name", name="uq_custom_field_workspace_name"),
        CheckConstraint(enum_check("field_type", CUSTOM_FIELD_TYPES), name="field_type"),
        Index("ix_custom_field_workspace_id", "workspace_id"),
    )


class ProjectCustomField(TimestampMixin, Base):
    """A project's enablement of one workspace field, with its local settings."""

    __tablename__ = "project_custom_field"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), primary_key=True
    )
    field_id: Mapped[int] = mapped_column(
        ForeignKey("custom_field.id", ondelete="CASCADE"), primary_key=True
    )
    is_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    default_value: Mapped[object | None] = mapped_column(JSONB)
    position_key: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (Index("ix_project_custom_field_field_id", "field_id"),)


class TaskCustomFieldValue(TimestampMixin, Base):
    """One typed value for a task and field, with queryable projections.

    value_json is the canonical JSON value (the API shape). The projection
    columns are derived from it on every write: value_text (text and
    single-select option id), value_number, value_date, value_bool
    (checkbox) and option_ids (multi-select, GIN-indexed for containment).
    """

    __tablename__ = "task_custom_field_value"

    task_id: Mapped[int] = mapped_column(
        ForeignKey("task.id", ondelete="CASCADE"), primary_key=True
    )
    field_id: Mapped[int] = mapped_column(
        ForeignKey("custom_field.id", ondelete="CASCADE"), primary_key=True
    )
    value_json: Mapped[object] = mapped_column(JSONB, nullable=False)
    value_text: Mapped[str | None] = mapped_column(Text)
    value_number: Mapped[Decimal | None] = mapped_column(Numeric(24, 6))
    value_date: Mapped[date | None] = mapped_column(Date)
    value_bool: Mapped[bool | None] = mapped_column(Boolean)
    option_ids: Mapped[list[str] | None] = mapped_column(ARRAY(Text))

    __table_args__ = (
        Index("ix_task_custom_field_value_field_text", "field_id", "value_text"),
        Index("ix_task_custom_field_value_field_number", "field_id", "value_number"),
        Index("ix_task_custom_field_value_field_date", "field_id", "value_date"),
        Index("ix_task_custom_field_value_field_bool", "field_id", "value_bool"),
        Index(
            "ix_task_custom_field_value_option_ids",
            "option_ids",
            postgresql_using="gin",
        ),
    )

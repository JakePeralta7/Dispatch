"""Automation rules and their append-only run log (EAB-91).

``automation_rule`` is the authored rule: one trigger, an ordered condition
tree and an ordered action list stored as validated JSONB, owned by a project
(``project_id`` set) or shared across a workspace (``project_id`` NULL). The
``version`` column is the optimistic-concurrency token for edits and the
snapshot copied into every run so a run log stays explainable after the rule
changes.

``automation_run`` is both the execution queue and the audit log: the event
collector inserts ``pending`` rows (one per rule/event via the unique
``dedupe_key``), the scheduler claims them through ``automation.run`` jobs and the
engine advances them through ``running`` to a terminal status with per-action
results, duration and error. Runs deliberately outlive neither their rule
(CASCADE) nor their task (SET NULL): deleting a rule removes its history, but
deleting a task keeps the log row.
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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check
from app.vocabularies import (
    AUTOMATION_RUN_SOURCES,
    AUTOMATION_RUN_STATUSES,
    AUTOMATION_TRIGGERS,
)


class AutomationRule(TimestampMixin, Base):
    """One authored automation rule, project- or workspace-scoped."""

    __tablename__ = "automation_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    # NULL means the rule applies to every project in the workspace.
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    trigger: Mapped[str] = mapped_column(String(50), nullable=False)
    trigger_config: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    #: {"match": "all"|"any", "items": [AutomationCondition, ...]}
    conditions: Mapped[dict[str, object]] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: {"match": "all", "items": []},
        server_default=text('\'{"match": "all", "items": []}\'::jsonb'),
    )
    actions: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    #: Who the rule acts as. NULL falls back to the creator at run time.
    run_as_user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    position: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    #: Last scheduler-driven firing (scheduled/due triggers), for interval
    #: bucketing. Activity-driven rules do not write it.
    last_triggered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Last finished run of any source, for the rules list ("Last run").
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(enum_check("trigger", AUTOMATION_TRIGGERS), name="trigger"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("position >= 0", name="position_nonnegative"),
        Index("ix_automation_rule_workspace_id", "workspace_id"),
        Index("ix_automation_rule_project_id_position", "project_id", "position"),
        # Names are unique per scope, case-insensitively; the service check is
        # friendly, these indexes are the race-proof authority.
        Index(
            "uq_automation_rule_project_name",
            "project_id",
            func.lower(text("name")),
            unique=True,
            postgresql_where=text("project_id IS NOT NULL"),
        ),
        Index(
            "uq_automation_rule_workspace_name",
            "workspace_id",
            func.lower(text("name")),
            unique=True,
            postgresql_where=text("project_id IS NULL"),
        ),
    )


class AutomationRun(TimestampMixin, Base):
    """Execution queue row and audit entry for one rule firing."""

    __tablename__ = "automation_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rule_id: Mapped[int] = mapped_column(
        ForeignKey("automation_rule.id", ondelete="CASCADE"), nullable=False
    )
    #: Rule version at enqueue time; the run log explains itself even after edits.
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger: Mapped[str] = mapped_column(String(50), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    activity_id: Mapped[int | None] = mapped_column(
        ForeignKey("activity_event.id", ondelete="SET NULL")
    )
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id", ondelete="SET NULL"))
    #: Effective actor the rule ran as (NULL = system).
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    #: Chain depth: 0 is a user-originated event, 1 the first rule reaction ...
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    #: Retry generation; each manual retry enqueues a new scheduler job key.
    attempt: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    #: Idempotency across scans/retries, e.g. "activity:12:34" or "due:12:34:due_soon:2026-01-02".
    dedupe_key: Mapped[str | None] = mapped_column(String(200))
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    #: Ordered per-action results: [{"type", "status", "detail", "task_id"}].
    actions: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )

    __table_args__ = (
        CheckConstraint(enum_check("status", AUTOMATION_RUN_STATUSES), name="status"),
        CheckConstraint(enum_check("source", AUTOMATION_RUN_SOURCES), name="source"),
        CheckConstraint(enum_check("trigger", AUTOMATION_TRIGGERS), name="trigger"),
        CheckConstraint("depth >= 0 AND depth <= 3", name="depth_range"),
        CheckConstraint("attempt >= 0", name="attempt_nonnegative"),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="duration_nonnegative"),
        UniqueConstraint("dedupe_key", name="uq_automation_run_dedupe_key"),
        Index("ix_automation_run_rule_id_id", "rule_id", "id"),
        Index("ix_automation_run_status_id", "status", "id"),
        Index("ix_automation_run_created_at", "created_at"),
        # FK-side indexes: activity retention bulk-deletes activity rows
        # (ON DELETE SET NULL), and task/user deletion nulls the other refs.
        Index("ix_automation_run_activity_id", "activity_id"),
        Index("ix_automation_run_task_id", "task_id"),
        Index("ix_automation_run_actor_id", "actor_id"),
    )

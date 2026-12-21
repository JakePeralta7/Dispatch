"""Strategy domain: goals (objectives/key results) and portfolios of projects.

A goal lives at workspace scope and tracks progress either manually or rolled
up from linked projects/tasks. A portfolio groups projects for a health
rollup. Both are workspace-visible resources; every rollup is computed at read
time under the caller's project-private visibility (hidden linked projects
and tasks are omitted, never counted or named). Links are join rows so the
cap and ordering are service rules, not schema constraints.
"""

from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check
from app.vocabularies import GOAL_KINDS, GOAL_PROGRESS_MODES, GOAL_STATUSES


class Goal(TimestampMixin, Base):
    """A workspace objective or key result with an optimistic ``version``."""

    __tablename__ = "goal"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    #: Key results may point at one objective in the same workspace.
    parent_goal_id: Mapped[int | None] = mapped_column(ForeignKey("goal.id", ondelete="SET NULL"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="objective", server_default="objective"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="not_started", server_default="not_started"
    )
    progress_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual"
    )
    #: Manual progress (0-100); rollup modes compute it at read time.
    progress: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        CheckConstraint(enum_check("kind", GOAL_KINDS), name="kind"),
        CheckConstraint(enum_check("status", GOAL_STATUSES), name="status"),
        CheckConstraint(enum_check("progress_mode", GOAL_PROGRESS_MODES), name="progress_mode"),
        CheckConstraint("progress >= 0 AND progress <= 100", name="progress_range"),
        CheckConstraint("parent_goal_id IS NULL OR parent_goal_id <> id", name="parent_not_self"),
        Index("ix_goal_workspace_id", "workspace_id"),
        Index("ix_goal_parent_goal_id", "parent_goal_id"),
        Index("ix_goal_owner_id", "owner_id"),
    )


class GoalProject(TimestampMixin, Base):
    """Goal <-> project link (capped by the service)."""

    __tablename__ = "goal_project"

    goal_id: Mapped[int] = mapped_column(
        ForeignKey("goal.id", ondelete="CASCADE"), primary_key=True
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), primary_key=True
    )

    __table_args__ = (Index("ix_goal_project_project_id", "project_id"),)


class GoalTask(TimestampMixin, Base):
    """Goal <-> task link (capped by the service; deleted tasks are omitted)."""

    __tablename__ = "goal_task"

    goal_id: Mapped[int] = mapped_column(
        ForeignKey("goal.id", ondelete="CASCADE"), primary_key=True
    )
    task_id: Mapped[int] = mapped_column(
        ForeignKey("task.id", ondelete="CASCADE"), primary_key=True
    )

    __table_args__ = (Index("ix_goal_task_task_id", "task_id"),)


class Portfolio(TimestampMixin, Base):
    """A workspace-scoped group of projects with a health rollup."""

    __tablename__ = "portfolio"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        Index("ix_portfolio_workspace_id", "workspace_id"),
        Index("ix_portfolio_owner_id", "owner_id"),
    )


class PortfolioProject(TimestampMixin, Base):
    """Portfolio <-> project link (capped by the service)."""

    __tablename__ = "portfolio_project"

    portfolio_id: Mapped[int] = mapped_column(
        ForeignKey("portfolio.id", ondelete="CASCADE"), primary_key=True
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), primary_key=True
    )

    __table_args__ = (Index("ix_portfolio_project_project_id", "project_id"),)

"""Dashboard domain: saved dashboards, their widgets and per-user defaults.

A dashboard is a workspace-scoped saved report: filter criteria (projects,
statuses, assignees, priority, date range, timezone) plus an ordered list of
widgets. ``sharing`` follows the project-private model: ``private`` is
owner-only, ``project`` is readable by the members of ``project_id`` and
``workspace`` by every member of the owning workspace. Widgets are separate
rows so the widget model stays extensible (a new kind is a new CHECK value
plus a config validator, never a schema migration).
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check
from app.vocabularies import DASHBOARD_SHARINGS, DASHBOARD_WIDGET_KINDS


class Dashboard(TimestampMixin, Base):
    """A saved report: filters, sharing and an optimistic ``version``."""

    __tablename__ = "dashboard"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    #: Sharing scope when ``sharing == "project"``; also the project the
    #: owner started from (filters carry the actual project selection).
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    sharing: Mapped[str] = mapped_column(
        String(20), nullable=False, default="private", server_default="private"
    )
    #: Validated filter object (app.schemas.dashboards.DashboardFilters).
    filters: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        CheckConstraint(enum_check("sharing", DASHBOARD_SHARINGS), name="sharing"),
        Index("ix_dashboard_workspace_id", "workspace_id"),
        Index("ix_dashboard_project_id", "project_id"),
        Index("ix_dashboard_user_id", "user_id"),
    )


class DashboardWidget(TimestampMixin, Base):
    """One widget on a dashboard; ``config`` is validated per ``kind``."""

    __tablename__ = "dashboard_widget"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dashboard_id: Mapped[int] = mapped_column(
        ForeignKey("dashboard.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    config: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    position_key: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        CheckConstraint(enum_check("kind", DASHBOARD_WIDGET_KINDS), name="kind"),
        Index("ix_dashboard_widget_dashboard_position", "dashboard_id", "position_key"),
    )


class DashboardDefault(TimestampMixin, Base):
    """A user's default dashboard for one workspace (one row per user/workspace).

    Kept separate from the dashboard row so any dashboard a user can read --
    their own or a shared one -- can be their default without editing it.
    """

    __tablename__ = "dashboard_default"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), primary_key=True
    )
    dashboard_id: Mapped[int] = mapped_column(
        ForeignKey("dashboard.id", ondelete="CASCADE"), nullable=False
    )

    __table_args__ = (Index("ix_dashboard_default_dashboard_id", "dashboard_id"),)

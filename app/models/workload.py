"""Workload & capacity planning (E20): workspace settings and per-user capacity.

Estimates stay unitless integers on tasks; a workspace chooses whether those
numbers mean points or hours and sets a default weekly capacity. A per-user
override row refines that default; absence means "use the workspace default".
Both carry an optimistic ``version`` counter for concurrent edits.
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check
from app.vocabularies import WORKLOAD_ESTIMATE_UNITS


class WorkloadSetting(TimestampMixin, Base):
    """Workspace workload configuration: estimate unit + default weekly capacity."""

    __tablename__ = "workload_setting"

    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), primary_key=True
    )
    estimate_unit: Mapped[str] = mapped_column(
        String(16), nullable=False, default="points", server_default="points"
    )
    default_weekly_capacity: Mapped[int] = mapped_column(
        Integer, nullable=False, default=40, server_default=text("40")
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        CheckConstraint(enum_check("estimate_unit", WORKLOAD_ESTIMATE_UNITS), name="estimate_unit"),
        CheckConstraint(
            "default_weekly_capacity >= 1 AND default_weekly_capacity <= 10000",
            name="default_weekly_capacity_range",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
    )


class WorkloadCapacity(TimestampMixin, Base):
    """A per-user weekly capacity override for one workspace."""

    __tablename__ = "workload_capacity"

    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    weekly_capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        CheckConstraint(
            "weekly_capacity >= 1 AND weekly_capacity <= 10000",
            name="weekly_capacity_range",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        # The composite PK leads with workspace_id; user deletion still needs
        # a user-first index for the FK cascade.
        Index("ix_workload_capacity_user_id", "user_id"),
    )

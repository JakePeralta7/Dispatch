"""Workspace/project structure: workspaces, members, projects, boards, statuses."""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import (
    PROJECT_ROLES,
    TASK_CATEGORIES,
    WORKSPACE_ROLES,
    SoftDeleteMixin,
    TimestampMixin,
    enum_check,
)
from app.vocabularies import DEPENDENCY_POLICIES

#: Project keys are 2-5 uppercase ASCII alphanumerics (``DSP``, ``WEB2``).
KEY_PREFIX_PATTERN = "^[0-9A-Z]{2,5}$"


class Workspace(TimestampMixin, SoftDeleteMixin, Base):
    """Top-level tenancy boundary; membership grants access to its projects."""

    __tablename__ = "workspace"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    slug: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("slug", name="uq_workspace_slug"),)


class WorkspaceMember(TimestampMixin, Base):
    """Role of a user inside a workspace (owner > admin > member > viewer)."""

    __tablename__ = "workspace_member"

    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)

    __table_args__ = (CheckConstraint(enum_check("role", WORKSPACE_ROLES), name="role"),)


class Project(TimestampMixin, SoftDeleteMixin, Base):
    """A project inside a workspace; tasks get human keys from ``key_prefix``."""

    __tablename__ = "project"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    slug: Mapped[str] = mapped_column(String(150), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(5), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    #: Blocked-transition policy for dependency enforcement (EAB-94).
    dependency_enforcement: Mapped[str] = mapped_column(
        String(16), nullable=False, default="warn", server_default="warn"
    )

    __table_args__ = (
        CheckConstraint(
            enum_check("dependency_enforcement", DEPENDENCY_POLICIES),
            name="dependency_enforcement",
        ),
        UniqueConstraint("workspace_id", "slug", name="uq_project_workspace_slug"),
        UniqueConstraint("workspace_id", "key_prefix", name="uq_project_workspace_key_prefix"),
        CheckConstraint(f"key_prefix ~ '{KEY_PREFIX_PATTERN}'", name="key_prefix"),
        Index("ix_project_workspace_id", "workspace_id"),
    )


class ProjectMember(TimestampMixin, Base):
    """Role of a user inside a project (same ranking as workspace roles)."""

    __tablename__ = "project_member"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)

    __table_args__ = (CheckConstraint(enum_check("role", PROJECT_ROLES), name="role"),)


class Board(TimestampMixin, Base):
    """A thin task container; columns are ``task_status`` rows in v1."""

    __tablename__ = "board"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    __table_args__ = (Index("ix_board_project_id", "project_id"),)


class TaskStatus(TimestampMixin, Base):
    """A board column/status; ``position_key`` orders columns fractionally."""

    __tablename__ = "task_status"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    color: Mapped[str | None] = mapped_column(String(20))
    position_key: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    wip_limit: Mapped[int | None] = mapped_column(Integer)
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    __table_args__ = (
        CheckConstraint(enum_check("category", TASK_CATEGORIES), name="category"),
        Index("ix_task_status_project_position", "project_id", "position_key"),
    )

"""Pydantic v2 request/response models for the workspace/project APIs.

Create and patch bodies are separate models: patch handling applies
``model_dump(exclude_unset=True)`` so an omitted field is a no-op while an
explicit ``null`` clears a nullable one. Read models serialize ``datetime``
as ISO-8601 (UTC offsets come from the timestamptz columns).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, cast

from pydantic import BaseModel, Field, StringConstraints

from app.models import Board, Project, ProjectMember, TaskStatus, User, Workspace, WorkspaceMember

Role = Literal["owner", "admin", "member", "viewer"]
StatusCategory = Literal["todo", "in_progress", "done"]

Name150 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
Name100 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
SlugValue = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=150, pattern=r"^[a-z0-9-]+$"),
]


class Items[T](BaseModel):
    """List envelope; every Task 4 collection uses this stable shape."""

    items: list[T]


# --- users -----------------------------------------------------------------


class UserRef(BaseModel):
    id: int
    username: str
    display_name: str


# --- workspaces ------------------------------------------------------------


class WorkspaceCreate(BaseModel):
    name: Name150
    slug: SlugValue | None = None
    description: str | None = None


class WorkspacePatch(BaseModel):
    name: Name150 | None = None
    description: str | None = None


class WorkspaceRead(BaseModel):
    id: int
    name: str
    slug: str
    description: str | None
    created_at: datetime
    updated_at: datetime
    role: Role


class WorkspaceMemberCreate(BaseModel):
    user_id: int
    role: Role


class WorkspaceMemberPatch(BaseModel):
    role: Role


class WorkspaceMemberRead(BaseModel):
    user_id: int
    username: str
    display_name: str
    role: Role
    created_at: datetime


# --- projects --------------------------------------------------------------


class ProjectCreate(BaseModel):
    name: Name150
    key_prefix: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)
    ]
    slug: SlugValue | None = None
    description: str | None = None


class ProjectPatch(BaseModel):
    name: Name150 | None = None
    description: str | None = None
    is_archived: bool | None = None


class ProjectRead(BaseModel):
    id: int
    workspace_id: int
    name: str
    slug: str
    key_prefix: str
    description: str | None
    is_archived: bool
    created_at: datetime
    updated_at: datetime
    role: Role


class ProjectMemberCreate(BaseModel):
    user_id: int
    role: Role


class ProjectMemberPatch(BaseModel):
    role: Role


class ProjectMemberRead(BaseModel):
    user_id: int
    username: str
    display_name: str
    role: Role
    created_at: datetime


# --- statuses --------------------------------------------------------------


class StatusCreate(BaseModel):
    name: Name100
    category: StatusCategory
    color: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None
    wip_limit: Annotated[int, Field(ge=0)] | None = None
    is_default: bool = False


class StatusPatch(BaseModel):
    name: Name100 | None = None
    category: StatusCategory | None = None
    color: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None
    wip_limit: Annotated[int, Field(ge=0)] | None = None
    is_default: bool | None = None
    # Positioning uses stable status ids; omitted means "leave in place".
    # Explicit ``null`` moves to the head (``after_status_id``) or tail
    # (``before_status_id``). Supplying both ids places the status between them.
    after_status_id: int | None = None
    before_status_id: int | None = None


class StatusRead(BaseModel):
    id: int
    project_id: int
    name: str
    color: str | None
    position_key: str
    category: StatusCategory
    wip_limit: int | None
    is_default: bool
    created_at: datetime
    updated_at: datetime


# --- boards ----------------------------------------------------------------


class BoardCreate(BaseModel):
    name: Name150
    is_default: bool = False


class BoardPatch(BaseModel):
    name: Name150 | None = None
    is_default: bool | None = None


class BoardRead(BaseModel):
    id: int
    project_id: int
    name: str
    is_default: bool
    created_at: datetime
    updated_at: datetime


# --- serializers -----------------------------------------------------------


def user_ref(user: User) -> UserRef:
    return UserRef(id=user.id, username=user.username, display_name=user.display_name)


def workspace_read(workspace: Workspace, role: str) -> WorkspaceRead:
    return WorkspaceRead(
        id=workspace.id,
        name=workspace.name,
        slug=workspace.slug,
        description=workspace.description,
        created_at=workspace.created_at,
        updated_at=workspace.updated_at,
        role=cast(Role, role),
    )


def workspace_member_read(member: WorkspaceMember, user: User) -> WorkspaceMemberRead:
    return WorkspaceMemberRead(
        user_id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=cast(Role, member.role),
        created_at=member.created_at,
    )


def project_read(project: Project, role: str) -> ProjectRead:
    return ProjectRead(
        id=project.id,
        workspace_id=project.workspace_id,
        name=project.name,
        slug=project.slug,
        key_prefix=project.key_prefix,
        description=project.description,
        is_archived=project.is_archived,
        created_at=project.created_at,
        updated_at=project.updated_at,
        role=cast(Role, role),
    )


def project_member_read(member: ProjectMember, user: User) -> ProjectMemberRead:
    return ProjectMemberRead(
        user_id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=cast(Role, member.role),
        created_at=member.created_at,
    )


def status_read(status: TaskStatus) -> StatusRead:
    return StatusRead(
        id=status.id,
        project_id=status.project_id,
        name=status.name,
        color=status.color,
        position_key=status.position_key,
        category=cast(StatusCategory, status.category),
        wip_limit=status.wip_limit,
        is_default=status.is_default,
        created_at=status.created_at,
        updated_at=status.updated_at,
    )


def board_read(board: Board) -> BoardRead:
    return BoardRead(
        id=board.id,
        project_id=board.project_id,
        name=board.name,
        is_default=board.is_default,
        created_at=board.created_at,
        updated_at=board.updated_at,
    )

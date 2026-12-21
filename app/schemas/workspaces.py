"""Workspace and workspace-membership models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, cast

from pydantic import BaseModel

from app.models import User, Workspace, WorkspaceMember
from app.schemas.common import Name150, Role, SlugValue

#: What a guest may do inside one granted project.
GuestAccess = Literal["read", "comment"]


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


# --- guests (E19) -----------------------------------------------------------


class GuestProjectGrant(BaseModel):
    """One explicit project grant for a guest: read-only or comment access."""

    project_id: int
    access: GuestAccess = "read"


class GuestCreate(BaseModel):
    """Invite an existing user as a workspace guest with explicit grants."""

    user_id: int
    project_grants: list[GuestProjectGrant] = []
    send_invitation: bool = False


class GuestPatch(BaseModel):
    """Replace a guest's project grants (the full desired set)."""

    project_grants: list[GuestProjectGrant]


class GuestProjectGrantRead(BaseModel):
    project_id: int
    project_name: str
    project_key: str
    access: GuestAccess
    role: Literal["viewer", "commenter"]


class GuestRead(BaseModel):
    """A workspace guest with their grants (admin-only view)."""

    workspace_id: int
    user_id: int
    username: str
    display_name: str
    project_grants: list[GuestProjectGrantRead]
    created_at: datetime
    updated_at: datetime

"""Project and project-membership models."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, cast

from pydantic import BaseModel, StringConstraints

from app.models import Project, ProjectMember, User
from app.schemas.common import Name150, Role, SlugValue
from app.vocabularies import DependencyPolicy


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
    #: Dependency policy when a blocked task moves into an in-progress status.
    dependency_enforcement: DependencyPolicy | None = None


class ProjectRead(BaseModel):
    id: int
    workspace_id: int
    name: str
    slug: str
    key_prefix: str
    description: str | None
    is_archived: bool
    dependency_enforcement: DependencyPolicy = "warn"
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


def project_read(project: Project, role: str) -> ProjectRead:
    return ProjectRead(
        id=project.id,
        workspace_id=project.workspace_id,
        name=project.name,
        slug=project.slug,
        key_prefix=project.key_prefix,
        description=project.description,
        is_archived=project.is_archived,
        dependency_enforcement=cast(DependencyPolicy, project.dependency_enforcement),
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

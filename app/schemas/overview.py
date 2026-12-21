"""Project overview and status-update models.

The overview brief and status-update bodies are Lexical editor JSON; the
server derives their plain text (app.editor_text) and never trusts a
client-sent text. Resource URLs are validated by the service (absolute
http/https only) before they are stored.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.models import ProjectOverview, ProjectResource, ProjectStatusUpdate, User
from app.schemas.common import Name150
from app.schemas.users import UserRef, user_ref
from app.vocabularies import ProjectStatusState

KeyFactLabel = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
KeyFactValue = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]
StatusUpdateTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
ResourceUrl = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)
]


class KeyFact(BaseModel):
    """One label/value pair shown in the overview's key facts."""

    label: KeyFactLabel
    value: KeyFactValue


class ProjectOverviewPatch(BaseModel):
    """Partial overview edit; omitted fields are unchanged, null clears."""

    brief_json: dict[str, object] | None = None
    key_facts: list[KeyFact] | None = Field(default=None, max_length=50)
    #: Required optimistic-concurrency token: the stored version must match
    #: or the patch is a 409 (same rule as task PATCH).
    version: int = Field(ge=1)


class ProjectResourceCreate(BaseModel):
    label: Name150
    url: ResourceUrl


class ProjectResourcePatch(BaseModel):
    label: Name150 | None = None
    url: ResourceUrl | None = None


class ProjectResourceRead(BaseModel):
    id: int
    project_id: int
    label: str
    url: str
    position_key: str
    created_by: UserRef | None
    created_at: datetime
    updated_at: datetime


class ProjectResourceOrder(BaseModel):
    """The complete new order of a project's resources (a permutation)."""

    resource_ids: list[int] = Field(default_factory=list)


class StatusUpdateCreate(BaseModel):
    state: ProjectStatusState
    title: StatusUpdateTitle
    body_json: dict[str, object] | None = None


class StatusUpdatePatch(BaseModel):
    state: ProjectStatusState | None = None
    title: StatusUpdateTitle | None = None
    body_json: dict[str, object] | None = None
    #: Required optimistic-concurrency token: the stored version must match
    #: or the patch is a 409 (same rule as task PATCH).
    version: int = Field(ge=1)


class StatusUpdateSummary(BaseModel):
    """Compact row for the overview header (the latest update)."""

    id: int
    state: ProjectStatusState
    title: str
    author_id: int
    created_at: datetime


class StatusUpdateRead(BaseModel):
    id: int
    project_id: int
    author_id: int
    author: UserRef
    state: ProjectStatusState
    title: str
    body_json: dict[str, object] | None
    body_text: str
    edited_at: datetime | None
    version: int
    comment_count: int
    created_at: datetime
    updated_at: datetime


class ProjectOverviewRead(BaseModel):
    project_id: int
    brief_json: dict[str, object] | None
    brief_text: str
    key_facts: list[KeyFact]
    resources: list[ProjectResourceRead]
    #: Latest status-update state, or null when the project has none.
    health: ProjectStatusState | None
    latest_status_update: StatusUpdateSummary | None
    version: int
    updated_by: UserRef | None
    updated_at: datetime | None


def key_facts_from(value: list[dict[str, object]]) -> list[KeyFact]:
    return [KeyFact.model_validate(item) for item in value]


def resource_read(row: ProjectResource, creator: User | None) -> ProjectResourceRead:
    return ProjectResourceRead(
        id=row.id,
        project_id=row.project_id,
        label=row.label,
        url=row.url,
        position_key=row.position_key,
        created_by=user_ref(creator) if creator is not None else None,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def status_update_read(
    row: ProjectStatusUpdate, author: User, *, comment_count: int = 0
) -> StatusUpdateRead:
    return StatusUpdateRead(
        id=row.id,
        project_id=row.project_id,
        author_id=row.author_id,
        author=user_ref(author),
        state=row.state,  # type: ignore[arg-type]  # CHECK-constrained
        title=row.title,
        body_json=row.body_json,
        body_text=row.body_text or "",
        edited_at=row.edited_at,
        version=row.version,
        comment_count=comment_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def status_update_summary(row: ProjectStatusUpdate) -> StatusUpdateSummary:
    return StatusUpdateSummary(
        id=row.id,
        state=row.state,  # type: ignore[arg-type]  # CHECK-constrained
        title=row.title,
        author_id=row.author_id,
        created_at=row.created_at,
    )


def overview_read(
    project_id: int,
    row: ProjectOverview | None,
    *,
    resources: list[ProjectResourceRead],
    health: ProjectStatusState | None,
    latest: ProjectStatusUpdate | None,
    updated_by: User | None,
) -> ProjectOverviewRead:
    return ProjectOverviewRead(
        project_id=project_id,
        brief_json=row.brief_json if row is not None else None,
        brief_text=(row.brief_text if row is not None else "") or "",
        key_facts=key_facts_from(row.key_facts) if row is not None else [],
        resources=resources,
        health=health,
        latest_status_update=status_update_summary(latest) if latest is not None else None,
        version=row.version if row is not None else 1,
        updated_by=user_ref(updated_by) if updated_by is not None else None,
        updated_at=row.updated_at if row is not None else None,
    )

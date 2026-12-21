"""Template API models: project snapshots, task templates and instantiation.

The project-template snapshot is a versioned JSON document stored on
``project_template.snapshot``. It is deliberately self-contained: statuses
and boards by name, custom-field definitions by name, tasks by a stable
per-snapshot ``ref`` with date *offsets* relative to the earliest source date,
and relations between refs. Instantiation can therefore create a project in
any workspace without depending on source ids.

Task templates are flat reusable definitions: default title/description/
priority/estimate/status name, custom-field values keyed by field name, tag
names and subtask definitions.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from app.schemas.common import Name100, Name150, Role, Title500
from app.schemas.export import ImportMessage
from app.schemas.projects import ProjectRead
from app.schemas.tasks import TaskPriority, TaskRead
from app.vocabularies import CustomFieldType, StatusCategory

#: Current snapshot format. Additive keys keep the major version; a breaking
#: shape change bumps it and instantiation rejects newer majors.
TEMPLATE_FORMAT_VERSION = "1.0.0"
TEMPLATE_FORMAT_MAJOR = 1

AssigneePolicy = Literal["drop", "owner", "caller", "preserve"]


class TemplateFieldOption(BaseModel):
    id: str
    label: str
    color: str | None = None


class TemplateField(BaseModel):
    """A custom-field definition plus its project enablement settings."""

    name: Name100
    field_type: CustomFieldType
    description: str | None = None
    options: list[TemplateFieldOption] = Field(default_factory=list)
    is_required: bool = False
    default_value: Any = None
    position: int = 0


class TemplateStatus(BaseModel):
    #: Stable per-snapshot ref; tasks point at it so duplicate names stay
    #: distinct. Optional for snapshots written before the ref existed.
    ref: str | None = None
    name: str
    color: str | None = None
    category: StatusCategory
    wip_limit: int | None = None
    is_default: bool
    position: int


class TemplateBoard(BaseModel):
    ref: str | None = None
    name: str
    is_default: bool


class TemplateAssignee(BaseModel):
    """The source assignee plus the project role they held in the snapshot."""

    user_id: int
    role: Role | None = None


class TemplateTask(BaseModel):
    """One task snapshot: refs, names and relative date offsets."""

    ref: str
    title: str
    description_json: dict[str, object] | None = None
    priority: TaskPriority = "none"
    status: str
    board: str | None = None
    #: Exact source rows when present (duplicate status/board names are legal).
    status_ref: str | None = None
    board_ref: str | None = None
    parent_ref: str | None = None
    #: Whole days from the snapshot anchor; null when the source field was null.
    start_offset: int | None = None
    due_offset: int | None = None
    estimate: int | None = None
    assignee: TemplateAssignee | None = None
    #: Additional collaborators; ``assignee`` stays the primary. Additive
    #: with a default so pre-E17 snapshots keep parsing.
    co_assignees: list[TemplateAssignee] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    #: {custom-field name: value}
    custom_fields: dict[str, Any] = Field(default_factory=dict)
    #: Opaque Task.custom_fields keys with no field definition behind them.
    legacy_custom_fields: dict[str, Any] = Field(default_factory=dict)
    position: int = 0


class TemplateRelation(BaseModel):
    """A relation between two task refs (blocks stored blocker -> blocked)."""

    task_ref: str
    other_ref: str
    relation: Literal["blocks", "related"]


class ProjectTemplateSnapshot(BaseModel):
    """The self-contained project snapshot stored on a template row."""

    format_version: str = TEMPLATE_FORMAT_VERSION
    source_project_id: int | None = None
    source_project_key: str | None = None
    project_description: str | None = None
    statuses: list[TemplateStatus]
    boards: list[TemplateBoard]
    fields: list[TemplateField] = Field(default_factory=list)
    tasks: list[TemplateTask] = Field(default_factory=list)
    relations: list[TemplateRelation] = Field(default_factory=list)
    #: Tag name -> colour captured from the source project.
    tag_colors: dict[str, str | None] = Field(default_factory=dict)


# --- project templates -------------------------------------------------------


class ProjectTemplateCreate(BaseModel):
    """Save an existing project as a template."""

    project_id: int
    name: Name150
    description: str | None = None


class ProjectTemplatePatch(BaseModel):
    name: Name150 | None = None
    description: str | None = None
    is_archived: bool | None = None


class ProjectTemplateRead(BaseModel):
    """Library-row summary (counts come from the snapshot)."""

    id: int
    workspace_id: int
    source_project_id: int
    name: str
    description: str | None
    is_archived: bool
    created_by_id: int | None
    status_count: int
    board_count: int
    field_count: int
    task_count: int
    subtask_count: int
    relation_count: int
    created_at: datetime
    updated_at: datetime


class ProjectTemplateDetailRead(ProjectTemplateRead):
    snapshot: ProjectTemplateSnapshot


class ProjectTemplateInstantiate(BaseModel):
    """Instantiation options: identity, schedule and assignee handling."""

    name: Name150 | None = None
    start_date: date | None = None
    owner_id: int | None = None
    skip_weekends: bool = False
    assignee_policy: AssigneePolicy = "drop"
    key_prefix: str | None = None


class TemplateInstantiateCounts(BaseModel):
    statuses: int = 0
    boards: int = 0
    fields: int = 0
    tasks: int = 0
    subtasks: int = 0
    relations: int = 0
    tags_created: int = 0
    tags_reused: int = 0
    assignees: int = 0


class ProjectTemplateInstantiateRead(BaseModel):
    project: ProjectRead
    counts: TemplateInstantiateCounts
    warnings: list[ImportMessage] = Field(default_factory=list)
    #: Snapshot task ref -> created task key.
    task_keys: dict[str, str] = Field(default_factory=dict)
    replayed: bool = False


# --- task templates ----------------------------------------------------------


class TaskTemplateSubtask(BaseModel):
    title: Title500
    priority: TaskPriority = "none"
    description_json: dict[str, object] | None = None
    estimate: Annotated[int, Field(ge=0)] | None = None


class TaskTemplateCreate(BaseModel):
    name: Name150
    description: str | None = None
    title: Title500
    description_json: dict[str, object] | None = None
    priority: TaskPriority = "none"
    estimate: Annotated[int, Field(ge=0)] | None = None
    status_name: Name100 | None = None
    custom_fields: dict[str, Any] | None = None
    tag_names: list[str] = Field(default_factory=list)
    subtasks: list[TaskTemplateSubtask] = Field(default_factory=list)


class TaskTemplatePatch(BaseModel):
    name: Name150 | None = None
    description: str | None = None
    title: Title500 | None = None
    description_json: dict[str, object] | None = None
    priority: TaskPriority | None = None
    estimate: Annotated[int, Field(ge=0)] | None = None
    status_name: Name100 | None = None
    custom_fields: dict[str, Any] | None = None
    tag_names: list[str] | None = None
    subtasks: list[TaskTemplateSubtask] | None = None
    is_archived: bool | None = None


class TaskTemplateRead(BaseModel):
    id: int
    workspace_id: int
    name: str
    description: str | None
    title: str
    description_json: dict[str, object] | None
    priority: TaskPriority
    estimate: int | None
    status_name: str | None
    custom_fields: dict[str, Any] | None
    tag_names: list[str]
    subtasks: list[TaskTemplateSubtask]
    is_archived: bool
    created_by_id: int | None
    created_at: datetime
    updated_at: datetime


class TaskTemplateInstantiate(BaseModel):
    """Overrides applied on top of the stored task definition."""

    title: Title500 | None = None
    status_id: int | None = None
    board_id: int | None = None
    assignee_id: int | None = None
    parent_task_id: int | None = None
    start_date: date | None = None
    due_date: date | None = None
    is_milestone: bool | None = None


class TaskTemplateInstantiateRead(BaseModel):
    task: TaskRead
    subtask_ids: list[int] = Field(default_factory=list)
    warnings: list[ImportMessage] = Field(default_factory=list)
    replayed: bool = False

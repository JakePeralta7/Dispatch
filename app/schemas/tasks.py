"""Task, tag, relation, board-column, and activity models."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal, cast

from pydantic import BaseModel, Field, StringConstraints, model_serializer

from app.models import ActivityEvent, Tag, Task, TaskStatus, User
from app.schemas.common import Name50, Title500
from app.schemas.custom_fields import CustomFieldValueInput, TaskCustomFieldValueRead
from app.schemas.recurrence import RecurrenceInput
from app.schemas.statuses import StatusSummary, status_summary
from app.schemas.users import UserRef, user_ref
from app.vocabularies import TaskPriority as TaskPriority

# Response shapes are frozen for the board/list UI: every task payload
# carries its rendered ``key`` (``PREFIX-number``), an embedded ``status``
# summary, an ``assignee`` summary (or null), live subtask rollup counts and
# the optimistic-concurrency ``version``. ``watching`` tells the board whether
# the caller watches the task. Detail adds subtasks, watchers, tags, relations.

RelationDirection = Literal["blocks", "blocked_by", "related"]


class TaskRead(BaseModel):
    id: int
    key: str
    task_number: int
    project_id: int
    workspace_id: int
    board_id: int | None
    parent_task_id: int | None
    title: str
    description_json: dict[str, object] | None
    description_text: str
    priority: TaskPriority
    status: StatusSummary
    status_id: int
    assignee: UserRef | None
    assignee_id: int | None
    creator_id: int
    due_date: date | None
    start_date: date | None
    estimate: int | None
    reminder_lead_minutes: int | None
    completed_at: datetime | None
    position_key: str
    version: int
    custom_fields: dict[str, object] | None
    custom_field_values: list[TaskCustomFieldValueRead] = Field(default_factory=list)
    subtask_total: int
    subtask_done: int
    attachment_count: int
    tag_ids: list[int]
    watching: bool
    created_at: datetime
    updated_at: datetime


class TagRead(BaseModel):
    id: int
    workspace_id: int
    name: str
    color: str | None
    created_at: datetime
    updated_at: datetime


class TaskKeyRead(BaseModel):
    """Lite task summary for by-key lookup (relations add-by-key)."""

    id: int
    key: str
    title: str
    status_id: int


class RelationRead(BaseModel):
    """One relation resolved from the requested task's perspective."""

    id: int
    direction: RelationDirection
    other_task_id: int
    other_key: str
    other_title: str


class TaskDetailRead(TaskRead):
    subtasks: list[TaskRead]
    watcher_ids: list[int]
    watchers: list[UserRef]
    tags: list[TagRead]
    relations: list[RelationRead]


class BoardColumnRead(BaseModel):
    status: StatusSummary
    wip_limit: int | None
    task_count: int
    tasks: list[TaskRead]


class BoardColumnsRead(BaseModel):
    board_id: int
    project_id: int
    columns: list[BoardColumnRead]


class ActivityRead(BaseModel):
    id: int
    workspace_id: int | None
    project_id: int | None
    task_id: int | None
    actor_id: int | None
    actor: UserRef | None
    verb: str
    changes: dict[str, object] | None
    created_at: datetime


class TaskCreate(BaseModel):
    title: Title500
    description_json: dict[str, object] | None = None
    status_id: int | None = None
    board_id: int | None = None
    parent_task_id: int | None = None
    priority: TaskPriority = "none"
    assignee_id: int | None = None
    due_date: date | None = None
    start_date: date | None = None
    estimate: Annotated[int, Field(ge=0)] | None = None
    reminder_lead_minutes: Annotated[int, Field(ge=0, le=10080)] | None = None
    custom_fields: dict[str, object] | None = None
    custom_field_values: list[CustomFieldValueInput] | None = None
    recurrence: RecurrenceInput | None = None
    after_task_id: int | None = None
    before_task_id: int | None = None


class TaskPatch(BaseModel):
    title: Title500 | None = None
    description_json: dict[str, object] | None = None
    priority: TaskPriority | None = None
    assignee_id: int | None = None
    due_date: date | None = None
    start_date: date | None = None
    estimate: Annotated[int, Field(ge=0)] | None = None
    reminder_lead_minutes: Annotated[int, Field(ge=0, le=10080)] | None = None
    custom_fields: dict[str, object] | None = None
    custom_field_values: list[CustomFieldValueInput] | None = None
    status_id: int | None = None
    after_task_id: int | None = None
    before_task_id: int | None = None
    # Required by the service layer (services.tasks.mutations._check_version):
    # omitted or null fails closed with 409 version_conflict.
    version: int | None = None


class TaskMove(BaseModel):
    status_id: int
    before_task_id: int | None = None
    after_task_id: int | None = None
    # Required by the service layer (see TaskPatch.version).
    version: int | None = None


class TagCreate(BaseModel):
    name: Name50
    color: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None


# --- bulk task operations ----------------------------------------------------
# One endpoint applies one operation to many tasks and answers per item:
# every item is reported as success, conflict (a 409-class state or version
# clash) or error (404/422/...), so a partial outcome is always explicit in
# the body and never silently dropped. Each savepoint commits or rolls back
# independently inside the request transaction.


class BulkTaskUpdateFields(BaseModel):
    """Field set shared by every item (an item may override it).

    Omitted members are untouched; an explicit null clears the nullable
    field (assignee, dates). add_tag_ids/remove_tag_ids are idempotent tag
    links, not versioned fields.
    """

    status_id: int | None = None
    assignee_id: int | None = None
    priority: TaskPriority | None = None
    due_date: date | None = None
    start_date: date | None = None
    add_tag_ids: list[int] | None = None
    remove_tag_ids: list[int] | None = None

    @model_serializer(mode="wrap")
    def _serialize_set_fields_only(self, handler: object) -> dict[str, object]:
        # A bulk field set is a patch: unset members must stay absent from
        # responses (the undo descriptor included) instead of serializing
        # as null, which would wrongly mean "clear this field".
        dumped: dict[str, object] = handler(self)  # type: ignore[operator]
        return {key: value for key, value in dumped.items() if key in self.model_fields_set}


class BulkTaskItem(BaseModel):
    task_id: int
    # Optional optimistic-concurrency guard for this item: when supplied and
    # stale the item is a version_conflict; when omitted the item applies
    # last-write-wins (the bulk contract is explicitly opt-in per item).
    expected_version: int | None = None


class BulkTaskUpdateItem(BulkTaskItem):
    fields: BulkTaskUpdateFields | None = None


class BulkTaskUpdate(BaseModel):
    operation: Literal["update"]
    items: Annotated[list[BulkTaskUpdateItem], Field(min_length=1, max_length=100)]
    fields: BulkTaskUpdateFields | None = None


class BulkTaskMoveItem(BulkTaskItem):
    status_id: int
    before_task_id: int | None = None
    after_task_id: int | None = None


class BulkTaskMove(BaseModel):
    operation: Literal["move"]
    items: Annotated[list[BulkTaskMoveItem], Field(min_length=1, max_length=100)]


class BulkTaskDelete(BaseModel):
    operation: Literal["delete"]
    items: Annotated[list[BulkTaskItem], Field(min_length=1, max_length=100)]


class BulkTaskRestore(BaseModel):
    operation: Literal["restore"]
    items: Annotated[list[BulkTaskItem], Field(min_length=1, max_length=100)]


BulkTaskOperation = Annotated[
    BulkTaskUpdate | BulkTaskMove | BulkTaskDelete | BulkTaskRestore,
    Field(discriminator="operation"),
]

BulkTaskOutcome = Literal["success", "conflict", "error"]


class BulkTaskUndo(BaseModel):
    """Client-side inverse of one successful item.

    For update/move re-apply fields with expected_version (the item's
    post-write version); for delete restore the task; for restore delete it
    again.
    """

    operation: Literal["update", "delete", "restore"]
    task_id: int
    expected_version: int | None = None
    fields: BulkTaskUpdateFields | None = None


class BulkTaskItemResult(BaseModel):
    task_id: int
    outcome: BulkTaskOutcome
    code: str | None = None
    message: str | None = None
    task: TaskRead | None = None
    current_version: int | None = None
    undo: BulkTaskUndo | None = None


class BulkTaskResult(BaseModel):
    operation: str
    results: list[BulkTaskItemResult]
    succeeded: int
    conflicts: int
    failed: int


class RelationCreate(BaseModel):
    related_task_id: int
    relation: Literal["blocks", "related"]


def task_read(
    task: Task,
    *,
    status: TaskStatus,
    assignee: User | None,
    key_prefix: str,
    subtask_total: int = 0,
    subtask_done: int = 0,
    attachment_count: int = 0,
    tag_ids: list[int] | None = None,
    watching: bool = False,
    custom_field_values: list[TaskCustomFieldValueRead] | None = None,
) -> TaskRead:
    return TaskRead(
        id=task.id,
        key=f"{key_prefix}-{task.task_number}",
        task_number=task.task_number,
        project_id=task.project_id,
        workspace_id=task.workspace_id,
        board_id=task.board_id,
        parent_task_id=task.parent_task_id,
        title=task.title,
        description_json=task.description_json,
        description_text=task.description_text or "",
        priority=cast(TaskPriority, task.priority),
        status=status_summary(status),
        status_id=task.status_id,
        assignee=user_ref(assignee) if assignee is not None else None,
        assignee_id=task.assignee_id,
        creator_id=task.creator_id,
        due_date=task.due_date,
        start_date=task.start_date,
        estimate=task.estimate,
        reminder_lead_minutes=task.reminder_lead_minutes,
        completed_at=task.completed_at,
        position_key=task.position_key,
        version=task.version,
        custom_fields=task.custom_fields,
        custom_field_values=custom_field_values or [],
        subtask_total=subtask_total,
        subtask_done=subtask_done,
        attachment_count=attachment_count,
        tag_ids=list(tag_ids) if tag_ids is not None else [],
        watching=watching,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


def tag_read(tag: Tag) -> TagRead:
    return TagRead(
        id=tag.id,
        workspace_id=tag.workspace_id,
        name=tag.name,
        color=tag.color,
        created_at=tag.created_at,
        updated_at=tag.updated_at,
    )


def activity_read(event: ActivityEvent, actor: User | None) -> ActivityRead:
    return ActivityRead(
        id=event.id,
        workspace_id=event.workspace_id,
        project_id=event.project_id,
        task_id=event.task_id,
        actor_id=event.actor_id,
        actor=user_ref(actor) if actor is not None else None,
        verb=event.verb,
        changes=event.changes,
        created_at=event.created_at,
    )

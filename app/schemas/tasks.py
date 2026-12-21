"""Task, tag, relation, board-column, and activity models."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal, cast

from pydantic import BaseModel, Field, StringConstraints

from app.models import ActivityEvent, Tag, Task, TaskStatus, User
from app.schemas.approvals import TaskApprovalRead
from app.schemas.common import Name50, Title500
from app.schemas.custom_fields import CustomFieldValueInput, TaskCustomFieldValueRead
from app.schemas.recurrence import RecurrenceInput
from app.schemas.statuses import StatusSummary, status_summary
from app.schemas.users import UserRef, user_ref
from app.vocabularies import ApprovalDecision, ApprovalState
from app.vocabularies import TaskPriority as TaskPriority

# Response shapes are frozen for the board/list UI: every task payload
# carries its rendered ``key`` (``PREFIX-number``), an embedded ``status``
# summary, an ``assignee`` summary (or null), live subtask rollup counts and
# the optimistic-concurrency ``version``. ``watching`` tells the board whether
# the caller watches the task. Detail adds subtasks, watchers, tags, relations.

RelationDirection = Literal["blocks", "blocked_by", "related"]


class TaskAssigneeRead(BaseModel):
    """One assigned user; exactly one entry is primary when the list is non-empty."""

    user: UserRef
    is_primary: bool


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
    assignees: list[TaskAssigneeRead]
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
    #: A milestone is a checkpoint, not a unit of work; it always has a due date.
    is_milestone: bool = False
    #: Derived finish-to-start state over visible ``blocks`` relations: at
    #: least one live blocker sits in a non-done status.
    is_blocked: bool = False
    #: Counts of visible live blockers / tasks this task blocks.
    blocked_by_count: int = 0
    blocks_count: int = 0
    #: The live ids behind those counts (blockers of this task, and the tasks
    #: it blocks), for the timeline's dependency arrows.
    blocked_by_task_ids: list[int] = Field(default_factory=list)
    blocks_task_ids: list[int] = Field(default_factory=list)
    subtask_total: int
    subtask_done: int
    attachment_count: int
    #: Completed time tracked on this task across all users (seconds).
    time_tracked_seconds: int = 0
    tag_ids: list[int]
    watching: bool
    #: Compact approval summary (EAB-103) so list/board rows can badge and
    #: filter without a second request; detail adds the full approval object.
    approval_state: ApprovalState = "not_required"
    approval_pending: bool = False
    approval_approver_ids: list[int] = Field(default_factory=list)
    my_approval_decision: ApprovalDecision | None = None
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
    #: Current approval with approver decisions, caller affordances and the
    #: activity-backed history (EAB-103).
    approval: TaskApprovalRead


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
    assignees: list[int] | None = Field(
        default=None,
        max_length=100,
        description="Full set; assignee_id stays primary and joins it.",
    )
    due_date: date | None = None
    start_date: date | None = None
    estimate: Annotated[int, Field(ge=0)] | None = None
    reminder_lead_minutes: Annotated[int, Field(ge=0, le=10080)] | None = None
    custom_fields: dict[str, object] | None = None
    custom_field_values: list[CustomFieldValueInput] | None = None
    recurrence: RecurrenceInput | None = None
    is_milestone: bool | None = None
    after_task_id: int | None = None
    before_task_id: int | None = None


class TaskPatch(BaseModel):
    title: Title500 | None = None
    description_json: dict[str, object] | None = None
    priority: TaskPriority | None = None
    assignee_id: int | None = None
    assignees: list[int] | None = Field(
        default=None,
        max_length=100,
        description="Replace the set; assignee_id picks the primary.",
    )
    due_date: date | None = None
    start_date: date | None = None
    estimate: Annotated[int, Field(ge=0)] | None = None
    reminder_lead_minutes: Annotated[int, Field(ge=0, le=10080)] | None = None
    custom_fields: dict[str, object] | None = None
    custom_field_values: list[CustomFieldValueInput] | None = None
    status_id: int | None = None
    is_milestone: bool | None = None
    #: Dependency override: acknowledged blocked-transition warning (``warn``
    #: policy only; a ``block`` policy ignores it). Not an activity field.
    acknowledge_blockers: bool | None = None
    after_task_id: int | None = None
    before_task_id: int | None = None
    # Required by the service layer (services.tasks.mutations._check_version):
    # omitted or null fails closed with 409 version_conflict.
    version: int | None = None


class TaskMove(BaseModel):
    status_id: int
    #: See TaskPatch.acknowledge_blockers.
    acknowledge_blockers: bool | None = None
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
    # Full set replacement; assignee_id (when also sent) selects the primary.
    assignees: Annotated[list[int], Field(max_length=100)] | None = None
    priority: TaskPriority | None = None
    due_date: date | None = None
    start_date: date | None = None
    # Tag lists share the item cap so one request cannot fan out unbounded
    # tag lookups; duplicates are deduplicated by the service.
    add_tag_ids: Annotated[list[int], Field(max_length=100)] | None = None
    remove_tag_ids: Annotated[list[int], Field(max_length=100)] | None = None


class BulkTaskItem(BaseModel):
    task_id: int
    # Optional optimistic-concurrency guard for this item: when supplied and
    # stale the item is a version_conflict; when omitted the item applies
    # last-write-wins (the bulk contract is explicitly opt-in per item).
    expected_version: int | None = None


class BulkTaskUpdateItem(BulkTaskItem):
    fields: BulkTaskUpdateFields | None = None
    #: Acknowledge a blocked-transition warning for this item (warn policy).
    acknowledge_blockers: bool | None = None


class BulkTaskUpdate(BaseModel):
    operation: Literal["update"]
    items: Annotated[list[BulkTaskUpdateItem], Field(min_length=1, max_length=100)]
    fields: BulkTaskUpdateFields | None = None


class BulkTaskMoveItem(BulkTaskItem):
    status_id: int
    #: Acknowledge a blocked-transition warning for this item (warn policy).
    acknowledge_blockers: bool | None = None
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
    assignees: list[TaskAssigneeRead] | None = None,
    subtask_total: int = 0,
    subtask_done: int = 0,
    attachment_count: int = 0,
    time_tracked_seconds: int = 0,
    tag_ids: list[int] | None = None,
    watching: bool = False,
    approval_state: ApprovalState = "not_required",
    approval_pending: bool = False,
    approval_approver_ids: list[int] | None = None,
    my_approval_decision: ApprovalDecision | None = None,
    custom_field_values: list[TaskCustomFieldValueRead] | None = None,
    is_blocked: bool = False,
    blocked_by_count: int = 0,
    blocks_count: int = 0,
    blocked_by_task_ids: list[int] | None = None,
    blocks_task_ids: list[int] | None = None,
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
        assignees=assignees or [],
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
        is_milestone=task.is_milestone,
        is_blocked=is_blocked,
        blocked_by_count=blocked_by_count,
        blocks_count=blocks_count,
        blocked_by_task_ids=list(blocked_by_task_ids) if blocked_by_task_ids else [],
        blocks_task_ids=list(blocks_task_ids) if blocks_task_ids else [],
        subtask_total=subtask_total,
        subtask_done=subtask_done,
        attachment_count=attachment_count,
        time_tracked_seconds=time_tracked_seconds,
        tag_ids=list(tag_ids) if tag_ids is not None else [],
        watching=watching,
        approval_state=approval_state,
        approval_pending=approval_pending,
        approval_approver_ids=list(approval_approver_ids) if approval_approver_ids else [],
        my_approval_decision=my_approval_decision,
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

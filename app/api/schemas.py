"""Pydantic v2 request/response models for the workspace/project APIs.

Create and patch bodies are separate models: patch handling applies
``model_dump(exclude_unset=True)`` so an omitted field is a no-op while an
explicit ``null`` clears a nullable one. Read models serialize ``datetime``
as ISO-8601 (UTC offsets come from the timestamptz columns).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal, cast

from pydantic import BaseModel, Field, StringConstraints

from app.models import (
    ActivityEvent,
    ApiToken,
    Attachment,
    Board,
    Comment,
    Project,
    ProjectMember,
    SavedFilter,
    Tag,
    Task,
    TaskStatus,
    User,
    Workspace,
    WorkspaceMember,
)

Role = Literal["owner", "admin", "member", "viewer"]
StatusCategory = Literal["todo", "in_progress", "done"]

Name150 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
Name100 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Name50 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Title500 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
PasswordValue = Annotated[str, StringConstraints(max_length=1024)]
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


# --- tasks -----------------------------------------------------------------
#
# Response shapes are frozen for Task 9's board/list UI: every task payload
# carries its rendered ``key`` (``PREFIX-number``), an embedded ``status``
# summary, an ``assignee`` summary (or null), live subtask rollup counts and
# the optimistic-concurrency ``version``. ``watching`` tells the board whether
# the caller watches the task. Detail adds subtasks, watchers, tags, relations.

TaskPriority = Literal["none", "low", "medium", "high", "urgent"]
RelationDirection = Literal["blocks", "blocked_by", "related"]


class StatusSummary(BaseModel):
    id: int
    name: str
    color: str | None
    position_key: str
    category: StatusCategory
    wip_limit: int | None
    is_default: bool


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
    completed_at: datetime | None
    position_key: str
    version: int
    custom_fields: dict[str, object] | None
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
    custom_fields: dict[str, object] | None = None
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
    custom_fields: dict[str, object] | None = None
    status_id: int | None = None
    after_task_id: int | None = None
    before_task_id: int | None = None
    version: int | None = None


class TaskMove(BaseModel):
    status_id: int
    before_task_id: int | None = None
    after_task_id: int | None = None
    version: int | None = None


class TagCreate(BaseModel):
    name: Name50
    color: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None


class RelationCreate(BaseModel):
    related_task_id: int
    relation: Literal["blocks", "related"]


# --- comments ----------------------------------------------------------------
#
# Editor JSON is the source of truth; the server derives body_text from it
# and never trusts client-sent text. body_json=None (an empty editor)
# derives to "".


class CommentCreate(BaseModel):
    body_json: dict[str, object] | None = None


class CommentPatch(BaseModel):
    body_json: dict[str, object] | None = None


class CommentRead(BaseModel):
    id: int
    task_id: int
    author_id: int
    author: UserRef
    body_json: dict[str, object] | None
    body_text: str
    edited_at: datetime | None
    created_at: datetime
    updated_at: datetime


# --- attachments -----------------------------------------------------------


class AttachmentRead(BaseModel):
    id: int
    task_id: int
    comment_id: int | None
    uploaded_by: int
    uploader: UserRef
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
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


def status_summary(status: TaskStatus) -> StatusSummary:
    return StatusSummary(
        id=status.id,
        name=status.name,
        color=status.color,
        position_key=status.position_key,
        category=cast(StatusCategory, status.category),
        wip_limit=status.wip_limit,
        is_default=status.is_default,
    )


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
        completed_at=task.completed_at,
        position_key=task.position_key,
        version=task.version,
        custom_fields=task.custom_fields,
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


def comment_read(comment: Comment, author: User) -> CommentRead:
    return CommentRead(
        id=comment.id,
        task_id=comment.task_id,
        author_id=comment.author_id,
        author=user_ref(author),
        body_json=comment.body_json,
        body_text=comment.body_text or "",
        edited_at=comment.edited_at,
        created_at=comment.created_at,
        updated_at=comment.updated_at,
    )


def attachment_read(attachment: Attachment, uploader: User) -> AttachmentRead:
    return AttachmentRead(
        id=attachment.id,
        task_id=attachment.task_id,
        comment_id=attachment.comment_id,
        uploaded_by=attachment.uploaded_by,
        uploader=user_ref(uploader),
        filename=attachment.filename,
        content_type=attachment.content_type,
        size_bytes=attachment.size_bytes,
        sha256=attachment.sha256,
        created_at=attachment.created_at,
        updated_at=attachment.updated_at,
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


# --- search ------------------------------------------------------------------


class SearchResultRead(BaseModel):
    """One deduped search hit: the task plus where it matched."""

    task_id: int
    key: str
    title: str
    status: StatusSummary
    project_id: int
    project_name: str
    project_key: str
    matched_in: Literal["key", "title", "description", "comment"]


# --- saved filters -----------------------------------------------------------
#
# Criteria shape (validated server-side in app/api/saved_filters.py):
# {status_ids[], status_category, assignee_id|"me", project_ids[], tag_ids[],
#  due, q}. Saved filters are stored queries: clients replay criteria
# against the existing list endpoints; there is no execution endpoint.


class SavedFilterCreate(BaseModel):
    name: Name100
    project_id: int | None = None
    criteria: dict[str, object]


class SavedFilterPatch(BaseModel):
    name: Name100 | None = None
    project_id: int | None = None
    criteria: dict[str, object] | None = None


class SavedFilterRead(BaseModel):
    id: int
    name: str
    project_id: int | None
    criteria: dict[str, object]
    created_at: datetime
    updated_at: datetime


# --- inbox -------------------------------------------------------------------


class InboxEntryRead(BaseModel):
    id: int
    workspace_id: int | None
    project_id: int
    project_name: str
    project_key: str
    task_id: int
    task_key: str
    task_title: str
    actor_id: int | None
    actor: UserRef | None
    verb: str
    changes: dict[str, object] | None
    is_read: bool
    created_at: datetime


class InboxMarkRead(BaseModel):
    activity_ids: list[int]


class InboxMarkResult(BaseModel):
    marked: int


# --- API tokens --------------------------------------------------------------


class ApiTokenCreate(BaseModel):
    name: Name100
    scopes: list[str] | None = None


class ApiTokenRead(BaseModel):
    id: int
    name: str
    scopes: list[str]
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None


class ApiTokenCreatedRead(ApiTokenRead):
    """Creation response: the plaintext ``token`` appears here exactly once."""

    token: str


# --- project export ----------------------------------------------------------


class ExportAttachmentRead(BaseModel):
    id: int
    task_id: int
    comment_id: int | None
    uploaded_by: int
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    download_available: bool
    created_at: datetime
    updated_at: datetime


class ExportTaskRead(BaseModel):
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
    assignee_id: int | None
    creator_id: int
    due_date: date | None
    start_date: date | None
    estimate: int | None
    completed_at: datetime | None
    position_key: str
    version: int
    custom_fields: dict[str, object] | None
    attachment_count: int
    tags: list[TagRead]
    watcher_ids: list[int]
    relations: list[RelationRead]
    attachments: list[ExportAttachmentRead]
    created_at: datetime
    updated_at: datetime


class ExportCommentRead(BaseModel):
    id: int
    task_id: int
    author_id: int
    body_json: dict[str, object] | None
    body_text: str
    edited_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProjectExportRead(BaseModel):
    project: ProjectRead
    statuses: list[StatusRead]
    boards: list[BoardRead]
    tasks: list[ExportTaskRead]
    comments: list[ExportCommentRead]


# --- auth, setup, and instance-admin users ---------------------------------


class CsrfRead(BaseModel):
    csrf_token: str


class LoginCreate(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    password: PasswordValue


class UserRead(BaseModel):
    id: int
    username: str
    email: str | None
    display_name: str
    is_instance_admin: bool
    is_disabled: bool
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ChangePasswordCreate(BaseModel):
    current_password: PasswordValue
    new_password: PasswordValue


class SetupStatusRead(BaseModel):
    needs_admin: bool
    setup_completed: bool


class BootstrapCreate(BaseModel):
    setup_token: str
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    display_name: Name150
    password: PasswordValue
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] | None = None


class AdminUserCreate(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    display_name: Name150
    password: PasswordValue
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] | None = None
    is_instance_admin: bool = False


class AdminUserPatch(BaseModel):
    display_name: Name150 | None = None
    email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] | None = None
    is_disabled: bool | None = None
    is_instance_admin: bool | None = None


class AdminResetPasswordCreate(BaseModel):
    password: PasswordValue


def saved_filter_read(row: SavedFilter) -> SavedFilterRead:
    return SavedFilterRead(
        id=row.id,
        name=row.name,
        project_id=row.project_id,
        criteria=dict(row.criteria),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def api_token_read(row: ApiToken) -> ApiTokenRead:
    return ApiTokenRead(
        id=row.id,
        name=row.name,
        scopes=list(row.scopes),
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_used_at=row.last_used_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
    )


def user_read(user: User) -> UserRead:
    return UserRead(
        id=user.id,
        username=user.username,
        email=user.email,
        display_name=user.display_name,
        is_instance_admin=user.is_instance_admin,
        is_disabled=user.is_disabled,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )

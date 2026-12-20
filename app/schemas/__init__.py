"""Pydantic v2 request/response models, one module per domain.

Placement split (Wave 1, B4 step 1) of the former single-file
app/api/schemas.py; field definitions are unchanged. The package
now lives below the API layer (app.schemas, moved in
retrofit/task-12 fix round) so app.services can use these DTOs
without importing app.api. New code should import from the domain
module (app.schemas.tasks and so on); this package re-exports
every name. Read models serialize
datetime as ISO-8601 (UTC offsets come from the timestamptz
columns).
"""

from __future__ import annotations

from app.schemas.admin_users import (
    AdminResetPasswordCreate,
    AdminUserCreate,
    AdminUserPatch,
)
from app.schemas.attachments import (
    AttachmentRead,
    attachment_read,
)
from app.schemas.auth import (
    ChangePasswordCreate,
    CsrfRead,
    LoginCreate,
    OidcConfigRead,
)
from app.schemas.boards import (
    BoardCreate,
    BoardPatch,
    BoardRead,
    board_read,
)
from app.schemas.comments import (
    CommentCreate,
    CommentPatch,
    CommentRead,
    comment_read,
)
from app.schemas.common import (
    Items,
    Name50,
    Name100,
    Name150,
    PasswordValue,
    Role,
    SlugValue,
    StatusCategory,
    Title500,
)
from app.schemas.export import (
    ExportAttachmentRead,
    ExportCommentRead,
    ExportTaskRead,
    ExportUserRead,
    ImportCounts,
    ImportIdMap,
    ImportMessage,
    ProjectExportRead,
    ProjectImportFile,
    ProjectImportRead,
)
from app.schemas.inbox import (
    InboxEntryRead,
    InboxMarkRead,
    InboxMarkResult,
)
from app.schemas.projects import (
    ProjectCreate,
    ProjectMemberCreate,
    ProjectMemberPatch,
    ProjectMemberRead,
    ProjectPatch,
    ProjectRead,
    project_member_read,
    project_read,
)
from app.schemas.saved_filters import (
    SavedFilterCreate,
    SavedFilterPatch,
    SavedFilterRead,
    saved_filter_read,
)
from app.schemas.search import (
    SearchResultRead,
)
from app.schemas.setup import (
    BootstrapCreate,
    SetupStatusRead,
)
from app.schemas.statuses import (
    StatusCreate,
    StatusPatch,
    StatusRead,
    StatusSummary,
    status_read,
    status_summary,
)
from app.schemas.tasks import (
    ActivityRead,
    BoardColumnRead,
    BoardColumnsRead,
    RelationCreate,
    RelationDirection,
    RelationRead,
    TagCreate,
    TagRead,
    TaskCreate,
    TaskDetailRead,
    TaskKeyRead,
    TaskMove,
    TaskPatch,
    TaskPriority,
    TaskRead,
    activity_read,
    tag_read,
    task_read,
)
from app.schemas.token_reminders import RotationReminder, rotation_reminder
from app.schemas.tokens import (
    ApiTokenCreate,
    ApiTokenCreatedRead,
    ApiTokenRead,
    api_token_read,
)
from app.schemas.users import (
    UserRead,
    UserRef,
    user_read,
    user_ref,
)
from app.schemas.workspaces import (
    WorkspaceCreate,
    WorkspaceMemberCreate,
    WorkspaceMemberPatch,
    WorkspaceMemberRead,
    WorkspacePatch,
    WorkspaceRead,
    workspace_member_read,
    workspace_read,
)

__all__ = [
    "ActivityRead",
    "AdminResetPasswordCreate",
    "AdminUserCreate",
    "AdminUserPatch",
    "ApiTokenCreate",
    "ApiTokenCreatedRead",
    "ApiTokenRead",
    "AttachmentRead",
    "BoardColumnRead",
    "BoardColumnsRead",
    "BoardCreate",
    "BoardPatch",
    "BoardRead",
    "BootstrapCreate",
    "ChangePasswordCreate",
    "CommentCreate",
    "CommentPatch",
    "CommentRead",
    "CsrfRead",
    "ExportAttachmentRead",
    "ExportCommentRead",
    "ExportTaskRead",
    "ExportUserRead",
    "ImportCounts",
    "ImportIdMap",
    "ImportMessage",
    "InboxEntryRead",
    "InboxMarkRead",
    "InboxMarkResult",
    "Items",
    "LoginCreate",
    "OidcConfigRead",
    "Name100",
    "Name150",
    "Name50",
    "PasswordValue",
    "ProjectCreate",
    "ProjectExportRead",
    "ProjectImportFile",
    "ProjectImportRead",
    "ProjectMemberCreate",
    "ProjectMemberPatch",
    "ProjectMemberRead",
    "ProjectPatch",
    "ProjectRead",
    "RelationCreate",
    "RelationDirection",
    "RelationRead",
    "Role",
    "RotationReminder",
    "SavedFilterCreate",
    "SavedFilterPatch",
    "SavedFilterRead",
    "SearchResultRead",
    "SetupStatusRead",
    "SlugValue",
    "StatusCategory",
    "StatusCreate",
    "StatusPatch",
    "StatusRead",
    "StatusSummary",
    "TagCreate",
    "TagRead",
    "TaskCreate",
    "TaskDetailRead",
    "TaskKeyRead",
    "TaskMove",
    "TaskPatch",
    "TaskPriority",
    "TaskRead",
    "Title500",
    "UserRead",
    "UserRef",
    "WorkspaceCreate",
    "WorkspaceMemberCreate",
    "WorkspaceMemberPatch",
    "WorkspaceMemberRead",
    "WorkspacePatch",
    "WorkspaceRead",
    "activity_read",
    "api_token_read",
    "attachment_read",
    "board_read",
    "comment_read",
    "project_member_read",
    "project_read",
    "rotation_reminder",
    "saved_filter_read",
    "status_read",
    "status_summary",
    "tag_read",
    "task_read",
    "user_read",
    "user_ref",
    "workspace_member_read",
    "workspace_read",
]

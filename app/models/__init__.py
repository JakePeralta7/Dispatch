"""ORM models, one module per area.

Importing this package registers every table on :class:`app.db.Base.metadata`
(the Alembic environment and the test fixtures rely on that side effect).
"""

from __future__ import annotations

from app.models.approval import TaskApproval, TaskApprovalApprover
from app.models.automations import AutomationRule, AutomationRun
from app.models.base import (
    API_TOKEN_SCOPES,
    TASK_CATEGORIES,
    TASK_PRIORITIES,
    TASK_RELATIONS,
    WORKSPACE_ROLES,
    SoftDeleteMixin,
    TimestampMixin,
    utcnow,
)
from app.models.content import (
    ActivityEvent,
    Attachment,
    Comment,
    CommentMention,
    CommentReaction,
)
from app.models.custom_fields import CustomField, ProjectCustomField, TaskCustomFieldValue
from app.models.dashboards import Dashboard, DashboardDefault, DashboardWidget
from app.models.forms import Form, FormField, FormSubmission
from app.models.goals import Goal, GoalProject, GoalTask, Portfolio, PortfolioProject
from app.models.idempotency import TaskIdempotency
from app.models.identity import (
    ApiToken,
    InboxRead,
    MfaRecoveryCode,
    SavedFilter,
    SavedViewDefault,
    SecurityEvent,
    Session,
    SetupState,
    User,
    UserMfa,
)
from app.models.notifications import (
    EmailActionToken,
    EmailOutbox,
    Notification,
    NotificationMute,
    NotificationPreference,
    NotificationUnsubscribeToken,
    PushSubscription,
)
from app.models.overview import ProjectOverview, ProjectResource, ProjectStatusUpdate
from app.models.scheduler import (
    SchedulerJob,
    TaskRecurrence,
    TaskRecurrenceOccurrence,
    TaskReminder,
)
from app.models.settings import AppSettings, AppSettingSecret
from app.models.sharing import ShareLink
from app.models.task import (
    ProjectTaskSequence,
    Tag,
    Task,
    TaskAssignee,
    TaskRelation,
    TaskTag,
    TaskWatcher,
)
from app.models.templates import ProjectTemplate, TaskTemplate, TemplateInstantiation
from app.models.time_tracking import (
    MAX_ENTRY_SECONDS,
    MAX_WEEK_ENTRIES,
    TimeEntry,
    Timesheet,
    monday_of,
)
from app.models.webhooks import WebhookDelivery, WebhookSubscription
from app.models.workload import WorkloadCapacity, WorkloadSetting
from app.models.workspace import (
    Board,
    Project,
    ProjectMember,
    TaskStatus,
    Workspace,
    WorkspaceMember,
)

__all__ = [
    "API_TOKEN_SCOPES",
    "TASK_CATEGORIES",
    "TASK_PRIORITIES",
    "TASK_RELATIONS",
    "WORKSPACE_ROLES",
    "ActivityEvent",
    "ApiToken",
    "AutomationRule",
    "AutomationRun",
    "AppSettingSecret",
    "AppSettings",
    "Attachment",
    "Board",
    "Comment",
    "CommentMention",
    "CommentReaction",
    "CustomField",
    "EmailActionToken",
    "EmailOutbox",
    "Dashboard",
    "DashboardDefault",
    "DashboardWidget",
    "Form",
    "FormField",
    "FormSubmission",
    "Goal",
    "GoalProject",
    "GoalTask",
    "Portfolio",
    "PortfolioProject",
    "InboxRead",
    "MfaRecoveryCode",
    "Notification",
    "NotificationMute",
    "NotificationPreference",
    "NotificationUnsubscribeToken",
    "Project",
    "ProjectCustomField",
    "PushSubscription",
    "ProjectMember",
    "ProjectOverview",
    "ProjectResource",
    "ProjectStatusUpdate",
    "ProjectTaskSequence",
    "ProjectTemplate",
    "SavedFilter",
    "SavedViewDefault",
    "SchedulerJob",
    "SecurityEvent",
    "Session",
    "SetupState",
    "ShareLink",
    "SoftDeleteMixin",
    "Tag",
    "Task",
    "TaskApproval",
    "TaskApprovalApprover",
    "TaskAssignee",
    "TaskCustomFieldValue",
    "TaskIdempotency",
    "TaskRecurrence",
    "TaskRecurrenceOccurrence",
    "TaskRelation",
    "TaskStatus",
    "TaskTag",
    "TaskReminder",
    "TaskTemplate",
    "TaskWatcher",
    "TemplateInstantiation",
    "TimeEntry",
    "Timesheet",
    "MAX_ENTRY_SECONDS",
    "MAX_WEEK_ENTRIES",
    "monday_of",
    "TimestampMixin",
    "User",
    "UserMfa",
    "WebhookDelivery",
    "WebhookSubscription",
    "WorkloadCapacity",
    "WorkloadSetting",
    "Workspace",
    "WorkspaceMember",
    "utcnow",
]

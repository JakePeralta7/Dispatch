"""Canonical task vocabularies: one declaration per enum domain.

The Literal is the API contract; the tuple is the DB/validation form.
Every other declaration derives from these two names.
"""

from __future__ import annotations

from typing import Literal, get_args

StatusCategory = Literal["todo", "in_progress", "done"]
TaskPriority = Literal["none", "low", "medium", "high", "urgent"]
DueFilter = Literal["overdue", "today", "week", "none"]
#: The custom-field value types the API accepts. People/formula are
#: deliberately absent: they depend on multi-assignee (E17) and the deferred
#: formula work.
CustomFieldType = Literal["text", "number", "date", "single_select", "multi_select", "checkbox"]
RecurrenceFrequency = Literal["daily", "weekly", "monthly", "yearly"]
SchedulerJobStatus = Literal["pending", "running", "succeeded", "failed", "dead_letter"]
ReminderKind = Literal["due_soon", "overdue"]
#: Durable notification kinds (the email/digest half of E06; the in-app inbox
#: stays derived from activity). Reminder kinds reuse the same names.
NotificationType = Literal[
    "mention",
    "assignment",
    "comment",
    "due_soon",
    "overdue",
    "task_update",
    "approval_requested",
    "approval_decided",
    "mention",
    "assignment",
    "comment",
    "due_soon",
    "overdue",
    "task_update",
    "project_update",
]
DigestCadence = Literal["off", "immediate", "daily", "weekly"]
EmailOutboxStatus = Literal["pending", "sent", "failed", "dead_letter", "cancelled"]
EmailActionPurpose = Literal["password_reset", "invitation"]
#: In-app inbox filter groups (map to activity verbs / change keys).
InboxFilterType = Literal[
    "mention", "comment", "assignment", "reminder", "task", "approval", "project"
]

SavedViewLayout = Literal["list", "board", "calendar", "timeline"]
SavedViewSharing = Literal["private", "project"]

#: Approval state exposed by the API. not_required means the task has no
#: approval row; the stored row states are the rest (see APPROVAL_ROW_STATES).
ApprovalState = Literal[
    "not_required",
    "pending",
    "approved",
    "changes_requested",
    "rejected",
    "cancelled",
]
ApprovalRowState = Literal["pending", "approved", "changes_requested", "rejected", "cancelled"]
#: any: one approval decides; all: every approver must approve.
ApprovalPolicy = Literal["any", "all"]
#: One approver's vote; pending until they decide.
ApprovalDecision = Literal["pending", "approved", "changes_requested", "rejected"]

#: Dashboard sharing scope: private (owner), project (its members) or the
#: whole workspace.
DashboardSharing = Literal["private", "project", "workspace"]
#: Extensible widget kinds; each kind owns a config validator in
#: app.services.dashboards (add a literal + validator + UI renderer).
DashboardWidgetKind = Literal[
    "count", "completion", "overdue", "workload", "goal", "portfolio", "time"
]
#: Grouping dimension of the tracked-time widget.
DashboardTimeGroup = Literal["user", "project"]

#: Timesheet status: draft is implicit until the first submit, then persisted.
TimesheetStatus = Literal["draft", "submitted", "approved", "rejected"]
#: Grouping dimension of a count widget (a custom field needs field_id).
DashboardCountGroup = Literal["status", "assignee", "priority", "custom_field"]
#: Completion-over-time bucket width.
DashboardInterval = Literal["day", "week", "month"]

#: Automation rules (EAB-91): what fires a rule, what it may test and do,
#: and the run-log lifecycle. Triggers are event names; the scheduler owns
#: the time-based ones (due_soon/overdue/scheduled) and form.submitted is
#: reserved until a forms feature emits it.
AutomationTrigger = Literal[
    "task.created",
    "task.updated",
    "task.status_changed",
    "task.due_soon",
    "task.overdue",
    "comment.added",
    "form.submitted",
    "scheduled",
]
AutomationRunStatus = Literal["pending", "running", "succeeded", "failed", "skipped", "dead_letter"]
AutomationRunSource = Literal["activity", "scheduler", "manual"]
AutomationConditionField = Literal[
    "status",
    "category",
    "assignee",
    "co_assignee",
    "priority",
    "tags",
    "custom_field",
    "due_date",
    "start_date",
    "title",
    "description",
]
AutomationOperator = Literal[
    "eq",
    "ne",
    "in",
    "not_in",
    "contains",
    "not_contains",
    "is_empty",
    "is_not_empty",
    "before",
    "after",
    "within_days",
]
AutomationActionType = Literal[
    "assign",
    "add_assignee",
    "set_status",
    "set_priority",
    "set_due_date",
    "set_start_date",
    "add_tags",
    "remove_tags",
    "add_watcher",
    "add_comment",
    "notify",
    "create_task",
    "call_webhook",
    "set_board",
    "set_custom_field",
]
#: Project status-update states (EAB-98). The latest live update drives the
#: project header health chip; "complete" is a state, not an archive flag.
ProjectStatusState = Literal["on_track", "at_risk", "off_track", "on_hold", "complete"]

#: Strategy layer (E22): goals/OKRs and project portfolios.
GoalKind = Literal["objective", "key_result"]
GoalStatus = Literal["not_started", "on_track", "at_risk", "off_track", "completed", "cancelled"]
GoalProgressMode = Literal["manual", "projects", "tasks"]
#: Derived per-portfolio and per-project health states.
ProjectHealth = Literal["on_track", "at_risk", "off_track", "no_tasks"]
PortfolioHealth = Literal["on_track", "at_risk", "off_track", "no_tasks", "no_projects"]
#: Workload/capacity planning unit for task estimate totals. Estimates are
#: unitless integers on tasks; this only labels how the workspace counts them.
WorkloadEstimateUnit = Literal["points", "hours"]
#: Workload bucket width: a calendar week (Monday-Sunday) or month.
WorkloadGranularity = Literal["week", "month"]

TASK_CATEGORIES: tuple[StatusCategory, ...] = get_args(StatusCategory)
TASK_PRIORITIES: tuple[TaskPriority, ...] = get_args(TaskPriority)
DUE_FILTERS: tuple[DueFilter, ...] = get_args(DueFilter)
CUSTOM_FIELD_TYPES: tuple[CustomFieldType, ...] = get_args(CustomFieldType)
SAVED_VIEW_LAYOUTS: tuple[SavedViewLayout, ...] = get_args(SavedViewLayout)
SAVED_VIEW_SHARINGS: tuple[SavedViewSharing, ...] = get_args(SavedViewSharing)
APPROVAL_STATES: tuple[ApprovalState, ...] = get_args(ApprovalState)
APPROVAL_ROW_STATES: tuple[ApprovalRowState, ...] = get_args(ApprovalRowState)
APPROVAL_POLICIES: tuple[ApprovalPolicy, ...] = get_args(ApprovalPolicy)
APPROVAL_DECISIONS: tuple[ApprovalDecision, ...] = get_args(ApprovalDecision)
DASHBOARD_SHARINGS: tuple[DashboardSharing, ...] = get_args(DashboardSharing)
DASHBOARD_WIDGET_KINDS: tuple[DashboardWidgetKind, ...] = get_args(DashboardWidgetKind)
DASHBOARD_TIME_GROUPS: tuple[DashboardTimeGroup, ...] = get_args(DashboardTimeGroup)
TIMESHEET_STATUSES: tuple[TimesheetStatus, ...] = get_args(TimesheetStatus)
DASHBOARD_COUNT_GROUPS: tuple[DashboardCountGroup, ...] = get_args(DashboardCountGroup)
DASHBOARD_INTERVALS: tuple[DashboardInterval, ...] = get_args(DashboardInterval)
AUTOMATION_TRIGGERS: tuple[AutomationTrigger, ...] = get_args(AutomationTrigger)
AUTOMATION_RUN_STATUSES: tuple[AutomationRunStatus, ...] = get_args(AutomationRunStatus)
AUTOMATION_RUN_SOURCES: tuple[AutomationRunSource, ...] = get_args(AutomationRunSource)
AUTOMATION_CONDITION_FIELDS: tuple[AutomationConditionField, ...] = get_args(
    AutomationConditionField
)
AUTOMATION_OPERATORS: tuple[AutomationOperator, ...] = get_args(AutomationOperator)
AUTOMATION_ACTION_TYPES: tuple[AutomationActionType, ...] = get_args(AutomationActionType)
PROJECT_STATUS_STATES: tuple[ProjectStatusState, ...] = get_args(ProjectStatusState)
GOAL_KINDS: tuple[GoalKind, ...] = get_args(GoalKind)
GOAL_STATUSES: tuple[GoalStatus, ...] = get_args(GoalStatus)
GOAL_PROGRESS_MODES: tuple[GoalProgressMode, ...] = get_args(GoalProgressMode)
PROJECT_HEALTH_STATES: tuple[ProjectHealth, ...] = get_args(ProjectHealth)
PORTFOLIO_HEALTH_STATES: tuple[PortfolioHealth, ...] = get_args(PortfolioHealth)
WORKLOAD_ESTIMATE_UNITS: tuple[WorkloadEstimateUnit, ...] = get_args(WorkloadEstimateUnit)
WORKLOAD_GRANULARITIES: tuple[WorkloadGranularity, ...] = get_args(WorkloadGranularity)

#: Task-list grouping keys; a custom field is addressed as ``field:<id>``.
TASK_GROUP_FIELDS = ("status", "assignee", "priority", "due_date")

#: Types whose values come from the definition's option list.
SELECT_FIELD_TYPES: tuple[CustomFieldType, ...] = ("single_select", "multi_select")
RECURRENCE_FREQUENCIES: tuple[RecurrenceFrequency, ...] = get_args(RecurrenceFrequency)
SCHEDULER_JOB_STATUSES: tuple[SchedulerJobStatus, ...] = get_args(SchedulerJobStatus)
REMINDER_KINDS: tuple[ReminderKind, ...] = get_args(ReminderKind)

#: Outbound webhook event types. Subscriptions choose a subset; the outbox
#: maps committed activity verbs onto these names (app.services.webhooks).
WebhookEventType = Literal[
    "task.created",
    "task.updated",
    "task.moved",
    "task.deleted",
    "task.restored",
    "comment.created",
    "comment.updated",
    "comment.deleted",
    "comment.mentioned",
    "comment.resolved",
    "comment.unresolved",
    "attachment.created",
    "attachment.deleted",
    "project.updated",
    "project.archived",
    "project.status_updated",
    "project.imported",
    "status.created",
    "status.updated",
    "status.deleted",
    "task.approval_requested",
    "task.approval_decided",
    "task.approval_cancelled",
    "form.submitted",
    "webhook.test",
    # Automation rules (EAB-91) record their own activity verbs, so
    # subscribers can receive rule firings and failures like any other event.
    "automation.rule_fired",
    "automation.rule_failed",
]

WEBHOOK_EVENT_TYPES: tuple[WebhookEventType, ...] = get_args(WebhookEventType)

#: How a project treats a move into an in-progress status while the task has
#: unfinished blocking dependencies: ``off`` ignores them, ``warn`` requires an
#: explicit acknowledgement, ``block`` refuses the move.
DependencyPolicy = Literal["off", "warn", "block"]
DEPENDENCY_POLICIES: tuple[DependencyPolicy, ...] = get_args(DependencyPolicy)

NOTIFICATION_TYPES: tuple[NotificationType, ...] = get_args(NotificationType)
DIGEST_CADENCES: tuple[DigestCadence, ...] = get_args(DigestCadence)
EMAIL_OUTBOX_STATUSES: tuple[EmailOutboxStatus, ...] = get_args(EmailOutboxStatus)
EMAIL_ACTION_PURPOSES: tuple[EmailActionPurpose, ...] = get_args(EmailActionPurpose)
INBOX_FILTER_TYPES: tuple[InboxFilterType, ...] = get_args(InboxFilterType)

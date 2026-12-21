"""Shared argument schemas for tool registrations.

Keeping descriptions and constraints in one place means the MCP input schema
and the helper signatures cannot drift apart. Dispatch identifiers are
integers; a task key is the human-readable form such as DSP-123.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

#: Workspace roles (owner/admin/member/viewer/guest) plus the project-only
#: commenter grant.
Role = Literal["owner", "admin", "member", "commenter", "viewer", "guest"]

ShareScope = Literal["project", "board", "task"]

GuestAccess = Literal["read", "comment"]

ShareLinkId = Annotated[
    int,
    Field(description="Share-link id within its project.", ge=1),
]

ExpiresAt = Annotated[
    str | None,
    Field(
        description=(
            "Optional ISO 8601 expiry timestamp with timezone (for example "
            "2027-01-31T12:00:00+00:00); after it the link is a uniform 404."
        )
    ),
]

SharePassword = Annotated[
    str | None,
    Field(
        description=(
            "Optional link password (8-128 characters). It is hashed at rest and "
            "never returned; visitors unlock with it."
        ),
        min_length=8,
        max_length=128,
    ),
]

ProjectGrants = Annotated[
    list[dict[str, Any]] | None,
    Field(
        description=(
            "Project grants: objects {project_id, access} where access is 'read' "
            "(read-only) or 'comment' (read plus comment). Only live projects of "
            "the guest's workspace are accepted."
        )
    ),
]

WorkspaceId = Annotated[
    int,
    Field(description="Workspace id.", ge=1),
]

ProjectId = Annotated[
    int,
    Field(description="Project id.", ge=1),
]

BoardId = Annotated[
    int,
    Field(description="Board id.", ge=1),
]

StatusId = Annotated[
    int,
    Field(description="Task status id within a project.", ge=1),
]

TaskId = Annotated[
    int,
    Field(description="Task id.", ge=1),
]

TaskKey = Annotated[
    str,
    Field(
        description="Task key within its project (for example 'DSP-123').",
        min_length=1,
        max_length=64,
    ),
]

CommentId = Annotated[
    int,
    Field(description="Comment id.", ge=1),
]

ParentCommentId = Annotated[
    int,
    Field(description="Top-level comment id to reply to (replies are one level deep).", ge=1),
]

Emoji = Annotated[
    str,
    Field(
        description="Emoji reaction (1-32 characters, no '/').",
        min_length=1,
        max_length=32,
        pattern=r"^[^/]+$",
    ),
]

ResolvedFilter = Annotated[
    bool | None,
    Field(
        description=(
            "Filter top-level threads by resolved state; omit for every thread "
            "(replies follow their thread)."
        )
    ),
]

TagId = Annotated[
    int,
    Field(description="Tag id.", ge=1),
]

CustomFieldId = Annotated[
    int,
    Field(description="Custom field id (a workspace library definition).", ge=1),
]

UserId = Annotated[
    int,
    Field(description="User id.", ge=1),
]

TemplateId = Annotated[
    int,
    Field(description="Project or task template id.", ge=1),
]

FormId = Annotated[
    int,
    Field(description="Intake form id within its project.", ge=1),
]

DashboardId = Annotated[
    int,
    Field(description="Dashboard id.", ge=1),
]

DashboardWidgetId = Annotated[
    int,
    Field(description="Dashboard widget id.", ge=1),
]

GoalId = Annotated[
    int,
    Field(description="Goal id.", ge=1),
]

PortfolioId = Annotated[
    int,
    Field(description="Portfolio id.", ge=1),
]

TimeEntryId = Annotated[
    int,
    Field(description="Time entry id.", ge=1),
]

WeekStart = Annotated[
    str,
    Field(
        description="Timesheet week start date (a Monday, YYYY-MM-DD).",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    ),
]

DurationSeconds = Annotated[
    int,
    Field(description="Duration in seconds (1-86400, max 24 hours).", ge=1, le=86400),
]

TimeEntryVersion = Annotated[
    int,
    Field(description="Expected time entry or timesheet version; stale fails CONFLICT.", ge=1),
]

DateString = Annotated[
    str,
    Field(description="Calendar date as YYYY-MM-DD.", pattern=r"^\d{4}-\d{2}-\d{2}$"),
]

AssigneePolicy = Literal["drop", "owner", "caller", "preserve"]

AssigneeIds = Annotated[
    list[UserId] | None,
    Field(description="Assignee user ids; assignee_id (when in the set) is the primary."),
]

AttachmentId = Annotated[
    int,
    Field(description="Attachment id.", ge=1),
]

RelationId = Annotated[
    int,
    Field(description="Task relation id.", ge=1),
]

Page = Annotated[
    int,
    Field(description="1-based page number.", ge=1),
]

InboxType = Annotated[
    Literal["mention", "comment", "assignment", "reminder", "task"] | None,
    Field(
        description=(
            "Inbox filter group: mention, comment, assignment, reminder or task; "
            "omit for every entry."
        )
    ),
]

Limit = Annotated[
    int,
    Field(
        description=(
            "Maximum items to return (default 20). Values above "
            "DISPATCH_MAX_ROWS are clamped to that cap."
        ),
        ge=1,
    ),
]

Detail = Annotated[
    Literal["concise", "detailed"],
    Field(
        description=(
            "Output shape: 'detailed' (default) returns the full API object; "
            "'concise' drops rich-text duplicates, nested collections and "
            "empty fields to save context."
        )
    ),
]

Confirm = Annotated[
    bool,
    Field(
        description=(
            "Second gate for a destructive tool: must be true to apply. This is not "
            "human approval - call with dry_run=true first, review the plan, and "
            "optionally pass its plan_token back for a state-continuity check; the MCP "
            "client's tool-approval UI is the human gate."
        ),
    ),
]

DestructiveDryRun = Annotated[
    bool,
    Field(
        description=(
            "Preview only (default false): return the affected IDs/keys/names/counts "
            "and a short-lived plan_token without changing anything."
        ),
    ),
]

PlanToken = Annotated[
    str | None,
    Field(
        description=(
            "Opaque token from a dry_run=true preview. When supplied to the apply, a "
            "target that changed since that preview fails with CONFLICT (current state "
            "in the message) before anything is deleted."
        ),
        min_length=1,
        max_length=512,
    ),
]

IdempotencyKey = Annotated[
    str | None,
    Field(
        description=(
            "Optional 1-255 character retry key: repeating the same create with the same "
            "key and arguments returns the first result instead of a duplicate. Task "
            "creation forwards it to the Dispatch API; other creates replay from an "
            "in-process cache (lost on restart)."
        ),
        min_length=1,
        max_length=255,
    ),
]

ExpectedUpdatedAt = Annotated[
    str | None,
    Field(
        description=(
            "Optimistic concurrency check: the resource updated_at you last read. A "
            "mismatch returns CONFLICT with the current state and writes nothing. "
            "Omitted means no precondition."
        ),
    ),
]

ExportDocument = Annotated[
    dict[str, Any],
    Field(
        description=(
            "Project export JSON document (the object returned by export_project), "
            "including its versioned envelope. A document flagged truncated=true "
            "(tasks/comments capped by the export) is rejected: raise "
            "DISPATCH_MAX_ROWS and re-export."
        ),
    ),
]

DryRun = Annotated[
    bool,
    Field(
        description=(
            "Validate and map the import without writing (default true); "
            "set false to perform the import."
        ),
    ),
]

UserMap = Annotated[
    dict[str, str] | None,
    Field(
        description=(
            "Optional map from source user (username, email or id) to target "
            "username or email; unmapped optional references are dropped."
        ),
    ),
]

ImportSource = Annotated[
    Literal["auto", "csv", "asana", "monday", "trello", "jira"],
    Field(
        description=(
            "External export format: csv (generic), asana, monday (CSV or "
            "XLSX), trello (JSON) or jira; auto detects from the content."
        )
    ),
]

ColumnMap = Annotated[
    dict[str, Any] | None,
    Field(
        description=(
            "Optional CSV column mapping from Dispatch field (title, status, "
            "assignee, due_date, ...) to source header; custom_fields maps "
            "source headers to custom-field names."
        )
    ),
]

__all__ = [
    "AttachmentId",
    "BoardId",
    "ColumnMap",
    "CommentId",
    "Confirm",
    "AssigneePolicy",
    "CustomFieldId",
    "DashboardId",
    "DashboardWidgetId",
    "DateString",
    "DestructiveDryRun",
    "Detail",
    "DryRun",
    "Emoji",
    "ExpectedUpdatedAt",
    "ExpiresAt",
    "GuestAccess",
    "ExportDocument",
    "GoalId",
    "IdempotencyKey",
    "ImportSource",
    "InboxType",
    "Limit",
    "Page",
    "ParentCommentId",
    "PlanToken",
    "PortfolioId",
    "ProjectGrants",
    "ProjectId",
    "ResolvedFilter",
    "RelationId",
    "Role",
    "ShareLinkId",
    "SharePassword",
    "ShareScope",
    "StatusId",
    "TagId",
    "AssigneeIds",
    "TaskId",
    "TemplateId",
    "TaskKey",
    "TimeEntryId",
    "TimeEntryVersion",
    "DurationSeconds",
    "WeekStart",
    "UserId",
    "UserMap",
    "WorkspaceId",
]

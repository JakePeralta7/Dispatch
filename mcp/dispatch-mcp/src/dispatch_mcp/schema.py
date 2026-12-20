"""Shared argument schemas for tool registrations.

Keeping descriptions and constraints in one place means the MCP input schema
and the helper signatures cannot drift apart. Dispatch identifiers are
integers; a task key is the human-readable form such as DSP-123.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

Role = Literal["owner", "admin", "member", "viewer"]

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

TagId = Annotated[
    int,
    Field(description="Tag id.", ge=1),
]

UserId = Annotated[
    int,
    Field(description="User id.", ge=1),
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

Limit = Annotated[
    int,
    Field(
        description=(
            "Maximum items to return (default 50). Values above "
            "DISPATCH_MAX_ROWS are clamped to that cap."
        ),
        ge=1,
    ),
]

Confirm = Annotated[
    bool,
    Field(
        description=("Must be true to perform this destructive or hard-to-reverse operation."),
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

__all__ = [
    "AttachmentId",
    "BoardId",
    "CommentId",
    "Confirm",
    "DryRun",
    "ExportDocument",
    "Limit",
    "Page",
    "ProjectId",
    "RelationId",
    "Role",
    "StatusId",
    "TagId",
    "TaskId",
    "TaskKey",
    "UserId",
    "UserMap",
    "WorkspaceId",
]

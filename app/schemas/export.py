"""Project export/import wire models (JSON archive and its CSV source rows).

The JSON archive is a versioned envelope around a project snapshot:
````
{
  "project": {...}, "statuses": [...], "boards": [...],
  "tasks": [...], "comments": [...],
  "format_version": "1.0.0", "exported_at": "...", "app_version": "0.1.0",
  "source_project_key": "DSP", "users": [{id, username, email, display_name}]
}
```
`users` carries only the users referenced by the snapshot (assignees,
creators, watchers, comment authors and attachment uploaders) and never
credentials: there is no password hash, token or session field anywhere in
this module. `ProjectImportFile` is the lenient reader for that envelope
(the metadata fields are optional so the import service can report a
specific "old export" error instead of a generic Pydantic failure) and
`ProjectImportRead` is the import report shared by dry runs and real
imports.
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field

from app.schemas.boards import BoardRead
from app.schemas.projects import ProjectRead
from app.schemas.statuses import StatusRead, StatusSummary
from app.schemas.tasks import RelationRead, TagRead, TaskPriority
from app.vocabularies import ApprovalDecision, ApprovalPolicy, ApprovalRowState

#: Current archive format. Additive fields keep the major version; a
#: breaking shape change bumps it and import starts rejecting it.
FORMAT_VERSION = "1.1.0"
FORMAT_MAJOR = 1


class ExportUserRead(BaseModel):
    """A user referenced by the snapshot: identity only, never credentials."""

    id: int
    username: str
    email: str | None = None
    display_name: str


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


class ExportTaskAssigneeRead(BaseModel):
    """One archived assignee; the primary entry mirrors ``assignee_id``."""

    user_id: int
    is_primary: bool


class ExportTaskApprovalApproverRead(BaseModel):
    """One archived approver decision (users are re-mapped on import)."""

    user_id: int
    decision: ApprovalDecision = "pending"
    decided_at: datetime | None = None
    decision_note: str | None = None


class ExportTaskApprovalRead(BaseModel):
    """Archived approval state; additive so pre-EAB-103 archives parse."""

    state: ApprovalRowState
    policy: ApprovalPolicy = "any"
    round: int = 1
    requested_by_id: int | None = None
    requested_at: datetime
    decided_by_id: int | None = None
    decided_at: datetime | None = None
    decision_note: str | None = None
    approvers: list[ExportTaskApprovalApproverRead] = Field(default_factory=list)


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
    # Additive with a default: archives written before E17 still parse.
    assignees: list[ExportTaskAssigneeRead] = Field(default_factory=list)
    creator_id: int
    due_date: date | None
    start_date: date | None
    estimate: int | None
    completed_at: datetime | None
    position_key: str
    version: int
    custom_fields: dict[str, object] | None
    #: Additive with a default so pre-EAB-94 archives still parse.
    is_milestone: bool = False
    #: Additive with a default so pre-EAB-103 archives still parse.
    approval: ExportTaskApprovalRead | None = None
    attachment_count: int
    tags: list[TagRead]
    watcher_ids: list[int]
    relations: list[RelationRead]
    attachments: list[ExportAttachmentRead]
    created_at: datetime
    updated_at: datetime


class ExportCommentReactionRead(BaseModel):
    """One user's emoji reaction on an exported comment."""

    user_id: int
    emoji: str


class ExportCommentRead(BaseModel):
    id: int
    task_id: int
    author_id: int
    body_json: dict[str, object] | None
    body_text: str
    edited_at: datetime | None
    # Collaboration fields are additive with defaults: archives written
    # before E05 still parse, and old readers ignore the extra keys.
    parent_comment_id: int | None = None
    resolved_at: datetime | None = None
    resolved_by_id: int | None = None
    reactions: list[ExportCommentReactionRead] = Field(default_factory=list)
    mentioned_user_ids: list[int] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ExportTimeEntryRead(BaseModel):
    """One completed time entry in a project archive (1.1.0, additive).

    Only entries visible to the exporting caller are included (own entries
    for a plain member; every entry for an admin+); running timers are
    ephemeral and are not archived. `billable` defaults to true so 1.0
    archives (which never carried entries) remain compatible.
    """

    id: int
    task_id: int
    user_id: int
    work_date: date
    description: str | None = None
    billable: bool = True
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_seconds: int
    version: int = 1
    created_at: datetime
    updated_at: datetime


class ProjectArchivePayload(BaseModel):
    """The project snapshot itself, shared by export and import readers."""

    project: ProjectRead
    statuses: list[StatusRead]
    boards: list[BoardRead]
    tasks: list[ExportTaskRead]
    comments: list[ExportCommentRead]
    #: Additive in format 1.1.0; archives before EAB-101 parse with [].
    time_entries: list[ExportTimeEntryRead] = Field(default_factory=list)


class ProjectExportRead(ProjectArchivePayload):
    """The full JSON export envelope (see the module docstring)."""

    format_version: str = FORMAT_VERSION
    exported_at: datetime
    app_version: str
    source_project_key: str
    users: list[ExportUserRead] = Field(default_factory=list)


class ProjectImportFile(ProjectArchivePayload):
    """Lenient reader for an uploaded archive.

    The envelope fields are optional on purpose: a pre-envelope export parses
    and then fails the import service's explicit `format_version` check with
    a clear error, instead of dying on a missing-field Pydantic error. The
    `users` list may be absent (every user reference then falls back or is
    dropped with a warning).
    """

    format_version: str | None = None
    exported_at: datetime | None = None
    app_version: str | None = None
    source_project_key: str | None = None
    users: list[ExportUserRead] = Field(default_factory=list)


class ImportCounts(BaseModel):
    """How many entities an import created (or would create, on a dry run)."""

    statuses: int = 0
    boards: int = 0
    tasks: int = 0
    subtasks: int = 0
    tags_created: int = 0
    tags_reused: int = 0
    comments: int = 0
    attachments: int = 0
    time_entries: int = 0
    relations: int = 0
    watchers: int = 0


class ImportMessage(BaseModel):
    """One warning or error entry: a stable code plus a human message.

    ``row`` is the 1-based data row of an external CSV/XLSX/JSON source (the
    header is row 1) when the message belongs to one row; archive-level
    messages leave it null.
    """

    code: str
    message: str
    row: int | None = None


class ImportIdMap(BaseModel):
    """Source id -> target id for everything the import mapped.

    On a dry run, entities that would be created map to `0` (they have no id
    yet); existing rows (reused tags, matched users) carry their real id.
    `task_keys` maps source task keys to the keys in the new project.
    """

    statuses: dict[str, int] = Field(default_factory=dict)
    boards: dict[str, int] = Field(default_factory=dict)
    tasks: dict[str, int] = Field(default_factory=dict)
    comments: dict[str, int] = Field(default_factory=dict)
    attachments: dict[str, int] = Field(default_factory=dict)
    time_entries: dict[str, int] = Field(default_factory=dict)
    tags: dict[str, int] = Field(default_factory=dict)
    users: dict[str, int] = Field(default_factory=dict)
    task_keys: dict[str, str] = Field(default_factory=dict)


class ProjectImportRead(BaseModel):
    """The import report: dry runs and real imports share this shape."""

    dry_run: bool
    valid: bool
    project: ProjectRead | None = None
    counts: ImportCounts = Field(default_factory=ImportCounts)
    warnings: list[ImportMessage] = Field(default_factory=list)
    errors: list[ImportMessage] = Field(default_factory=list)
    id_map: ImportIdMap = Field(default_factory=ImportIdMap)
    #: Which importer produced this report ("dispatch" for the native archive).
    source: str = "dispatch"
    #: Resolved column mapping for external sources (target field -> header).
    mapping: dict[str, str] = Field(default_factory=dict)


class ImportSourceCapabilitiesRead(BaseModel):
    """Capability flags that drive API validation and the import UI."""

    supports_column_map: bool = False
    supports_project_name: bool = False
    supports_header_mapping: bool = False
    is_native_archive: bool = False


class ImportSourceSpecRead(BaseModel):
    """Public metadata for one in-repo import source."""

    id: str
    kind: str
    label: str
    short: str
    accept: str
    extensions: list[str] = Field(default_factory=list)
    hint: str
    capabilities: ImportSourceCapabilitiesRead = Field(default_factory=ImportSourceCapabilitiesRead)

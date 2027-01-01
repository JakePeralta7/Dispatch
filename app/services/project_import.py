"""Project import service: parse, validate, map and apply an archive.

External exports (CSV/XLSX/Trello JSON) arrive here already translated into
the same archive envelope by ``app.services.import_sources``; this module
therefore owns one pipeline for every source.

The import endpoint is a thin HTTP adapter; this module owns the whole
workflow:

* bounded parsing of the uploaded JSON archive (the router enforces the
  byte cap while streaming, this module the item caps);
* a versioned-envelope check (missing or newer-major format versions are
  rejected, an older major is accepted with a warning);
* a read-only planning pass that remaps every DB id to the target
  workspace: statuses and boards by name, tasks by key (parents before
  children), tags by workspace-scoped name, users by username/email with an
  optional user_map override, relations de-duplicated across the two export
  directions, position keys preserved and renormalised only on collision;
* a dry-run report (counts, warnings, errors, id_map preview) that writes
  nothing, and a real import that inserts the project and every entity plus
  one project.imported activity event in a single transaction, committing
  once and rolling back completely on any failure.

User policy (documented in the report): optional references (assignee,
watcher) are dropped with a warning when the source user cannot be matched
to a member of the target workspace; required references (task creator,
comment author, attachment uploader) fall back to the importing caller with
a warning. user_map entries are tried before the default username-then-
email match; an unresolved override falls through to it with a warning.
Credentials, tokens, sessions and password hashes are never read from or
written to the archive.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import cast

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.editor_text import derive_text
from app.errors import AppError, conflict
from app.models import (
    MAX_ENTRY_SECONDS,
    MAX_WEEK_ENTRIES,
    Attachment,
    Board,
    Comment,
    CommentMention,
    CommentReaction,
    Project,
    ProjectMember,
    ProjectTaskSequence,
    Tag,
    Task,
    TaskApproval,
    TaskApprovalApprover,
    TaskAssignee,
    TaskRelation,
    TaskStatus,
    TaskTag,
    TaskWatcher,
    TimeEntry,
    User,
    Workspace,
    WorkspaceMember,
    monday_of,
)
from app.models.workspace import KEY_PREFIX_PATTERN
from app.ordering import ALPHABET, KEY_WIDTH, initial_key, key_between
from app.schemas.boards import BoardRead
from app.schemas.export import (
    FORMAT_MAJOR,
    ExportAttachmentRead,
    ExportCommentRead,
    ExportTaskApprovalApproverRead,
    ExportTaskApprovalRead,
    ExportTaskRead,
    ExportTimeEntryRead,
    ExportUserRead,
    ImportCounts,
    ImportIdMap,
    ImportMessage,
    ProjectImportFile,
    ProjectImportRead,
)
from app.schemas.projects import ProjectRead, project_read
from app.schemas.statuses import StatusRead
from app.services.authz import require_workspace_role
from app.services.import_sources import (
    DEFAULT_IMPORT_SOURCE,
    IMPORT_SOURCES,
    SourceParseResult,
    detect_import_source,
    get_import_source_spec,
    list_import_source_specs,
    parse_import_source,
)
from app.services.slugs import slugify, unique_project_slug
from app.services.tasks import publish_activity_row

#: The router streams the multipart file through this byte cap. The export is
#: uncapped, so this is a transport guard, not the semantic bound (the item
#: caps below are): it is sized to hold an archive at those caps for ordinary
#: projects instead of refusing a legitimate large export.
MAX_IMPORT_BYTES = 64 * 1024 * 1024

#: Item caps: an archive larger than these is rejected before mapping.
MAX_STATUSES = 100
MAX_BOARDS = 100
MAX_TASKS = 10_000
MAX_COMMENTS = 50_000
MAX_REACTIONS_PER_COMMENT = 100
MAX_MENTIONS_PER_COMMENT = 100
MAX_ATTACHMENTS = 50_000
MAX_TIME_ENTRIES = 50_000
MAX_TAGS = 5_000
MAX_USERS = 10_000

#: Mirrors app.api.attachments.MAX_ATTACHMENTS_PER_TASK: the service layer
#: cannot import the API layer, and a restored archive must respect the same
#: per-task upload cap.
MAX_ATTACHMENTS_PER_TASK = 100

#: Reports stay bounded even for a hostile archive.
MAX_WARNINGS = 200
MAX_ERRORS = 200

#: PostgreSQL ``integer`` columns (task_number, wip_limit, estimate, version,
#: sequence next_number) are 32-bit and ``bigint`` (attachment size_bytes) is
#: 64-bit. Values outside those ranges raise a DataError at insert time, so
#: planning rejects them first.
INT32_MAX = 2**31 - 1
INT64_MAX = 2**63 - 1

#: Maximum JSON nesting accepted from one archive. Real editor documents are a
#: handful of levels deep; the bound keeps the editor walk and the JSONB bind
#: well inside Python's recursion limit.
MAX_ARCHIVE_DEPTH = 100

#: Postgres UTF-8 text cannot store NUL or lone surrogates: reject them at the
#: archive boundary instead of failing in the driver on insert.
_UNSTORABLE_TEXT = re.compile("[\x00\ud800-\udfff]")

_SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")


@dataclass
class StatusPlan:
    source: StatusRead
    name: str
    color: str | None
    category: str
    wip_limit: int | None
    position_key: str
    is_default: bool
    row: TaskStatus | None = None


@dataclass
class BoardPlan:
    source: BoardRead | None
    name: str
    is_default: bool
    row: Board | None = None


@dataclass
class TaskPlan:
    source: ExportTaskRead
    status: StatusPlan
    board: BoardPlan | None
    title: str
    description_text: str
    position_key: str
    creator_id: int
    assignee_id: int | None
    assignee_ids: list[int]
    watcher_ids: list[int]
    tags: list[Tag]
    approval: ExportTaskApprovalRead | None = None
    approval_approvers: list[tuple[int, ExportTaskApprovalApproverRead]] = field(
        default_factory=list
    )
    approval_requested_by_id: int | None = None
    approval_decided_by_id: int | None = None
    parent: TaskPlan | None = None
    row: Task | None = None


@dataclass
class CommentPlan:
    source: ExportCommentRead
    task: TaskPlan
    author_id: int
    body_text: str
    parent: CommentPlan | None = None
    resolved_at: datetime | None = None
    resolved_by_id: int | None = None
    reactions: list[tuple[int, str]] = field(default_factory=list)
    mentioned_user_ids: list[int] = field(default_factory=list)
    row: Comment | None = None


@dataclass
class AttachmentPlan:
    source: ExportAttachmentRead
    task: TaskPlan
    comment: CommentPlan | None
    uploaded_by: int
    row: Attachment | None = None


@dataclass
class RelationPlan:
    task: TaskPlan
    other: TaskPlan
    relation: str


@dataclass
class TimeEntryPlan:
    source: ExportTimeEntryRead
    task: TaskPlan
    user_id: int
    row: TimeEntry | None = None


@dataclass
class ImportPlan:
    payload: ProjectImportFile
    project_name: str = ""
    project_slug: str = ""
    project_key_prefix: str = ""
    project_description: str | None = None
    project_is_archived: bool = False
    next_task_number: int = 1
    statuses: list[StatusPlan] = field(default_factory=list)
    boards: list[BoardPlan] = field(default_factory=list)
    tasks: list[TaskPlan] = field(default_factory=list)
    comments: list[CommentPlan] = field(default_factory=list)
    attachments: list[AttachmentPlan] = field(default_factory=list)
    relations: list[RelationPlan] = field(default_factory=list)
    time_entries: list[TimeEntryPlan] = field(default_factory=list)
    new_tags: list[Tag] = field(default_factory=list)
    reused_tag_ids: set[int] = field(default_factory=set)
    tag_by_source_id: dict[int, Tag] = field(default_factory=dict)
    task_by_source_id: dict[int, TaskPlan] = field(default_factory=dict)
    task_by_source_key: dict[str, TaskPlan] = field(default_factory=dict)
    status_by_source_id: dict[int, StatusPlan] = field(default_factory=dict)
    board_by_source_id: dict[int, BoardPlan] = field(default_factory=dict)
    comment_by_source_id: dict[int, CommentPlan] = field(default_factory=dict)
    attachment_by_source_id: dict[int, AttachmentPlan] = field(default_factory=dict)
    time_entry_by_source_id: dict[int, TimeEntryPlan] = field(default_factory=dict)
    user_by_source_id: dict[int, int] = field(default_factory=dict)
    watcher_count: int = 0
    warnings: list[ImportMessage] = field(default_factory=list)
    errors: list[ImportMessage] = field(default_factory=list)
    _seen_warnings: set[tuple[str, str]] = field(default_factory=set)
    _warnings_truncated: bool = False
    _errors_truncated: bool = False

    def warn(self, code: str, message: str, row: int | None = None) -> None:
        if (code, message) in self._seen_warnings:
            return
        self._seen_warnings.add((code, message))
        if len(self.warnings) >= MAX_WARNINGS:
            if not self._warnings_truncated:
                self._warnings_truncated = True
                self.warnings.append(
                    ImportMessage(
                        code="warnings_truncated",
                        message="Further warnings were omitted.",
                    )
                )
            return
        self.warnings.append(ImportMessage(code=code, message=message, row=row))

    def fail(self, code: str, message: str, row: int | None = None) -> None:
        if len(self.errors) >= MAX_ERRORS:
            if not self._errors_truncated:
                self._errors_truncated = True
                self.errors.append(
                    ImportMessage(
                        code="errors_truncated",
                        message="Further errors were omitted.",
                    )
                )
            return
        self.errors.append(ImportMessage(code=code, message=message, row=row))

    def counts(self) -> ImportCounts:
        subtasks = sum(1 for task in self.tasks if task.source.parent_task_id is not None)
        return ImportCounts(
            statuses=len(self.statuses),
            boards=len(self.boards),
            tasks=len(self.tasks) - subtasks,
            subtasks=subtasks,
            tags_created=len(self.new_tags),
            tags_reused=len(self.reused_tag_ids),
            comments=len(self.comments),
            attachments=len(self.attachments),
            time_entries=len(self.time_entries),
            relations=len(self.relations),
            watchers=self.watcher_count,
        )

    def id_map(self) -> ImportIdMap:
        def row_id(value: int | None) -> int:
            return value if value is not None else 0

        return ImportIdMap(
            statuses={
                str(source_id): row_id(plan.row.id if plan.row is not None else None)
                for source_id, plan in self.status_by_source_id.items()
            },
            boards={
                str(source_id): row_id(plan.row.id if plan.row is not None else None)
                for source_id, plan in self.board_by_source_id.items()
            },
            tasks={
                str(source_id): row_id(plan.row.id if plan.row is not None else None)
                for source_id, plan in self.task_by_source_id.items()
            },
            comments={
                str(source_id): row_id(plan.row.id if plan.row is not None else None)
                for source_id, plan in self.comment_by_source_id.items()
            },
            attachments={
                str(source_id): row_id(plan.row.id if plan.row is not None else None)
                for source_id, plan in self.attachment_by_source_id.items()
            },
            time_entries={
                str(source_id): row_id(plan.row.id if plan.row is not None else None)
                for source_id, plan in self.time_entry_by_source_id.items()
            },
            tags={
                str(source_id): row_id(tag.id) for source_id, tag in self.tag_by_source_id.items()
            },
            users={str(source_id): target for source_id, target in self.user_by_source_id.items()},
            task_keys={
                task.source.key: f"{self.project_key_prefix}-{task.source.task_number}"
                for task in self.tasks
            },
        )


class _UserResolver:
    """Match archive users to target-workspace members.

    Precedence per source user: user_map override (keyed by source id, then
    username, then email), then a workspace-member match by username, then
    by case-insensitive email. Disabled users never match. Results are
    cached per source id; unresolved overrides warn once through the plan.
    """

    def __init__(
        self,
        plan: ImportPlan,
        source_users: dict[int, ExportUserRead],
        by_username: dict[str, User],
        by_email: dict[str, User],
        overrides: dict[str, str],
    ) -> None:
        self._plan = plan
        self._source_users = source_users
        self._by_username = by_username
        self._by_email = by_email
        self._overrides = overrides
        self._cache: dict[int, int | None] = {}
        self._warned_overrides: set[str] = set()

    @classmethod
    async def load(
        cls,
        db: AsyncSession,
        workspace_id: int,
        source_users: list[ExportUserRead],
        overrides: dict[str, str],
        plan: ImportPlan,
    ) -> _UserResolver:
        members = (
            await db.scalars(
                select(User)
                .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                .where(
                    WorkspaceMember.workspace_id == workspace_id,
                    User.is_disabled.is_(False),
                )
                .order_by(User.id)
            )
        ).all()
        by_username = {member.username: member for member in members}
        by_email: dict[str, User] = {}
        for member in members:
            if member.email:
                by_email.setdefault(member.email.lower(), member)
        source: dict[int, ExportUserRead] = {}
        for entry in source_users:
            if entry.id in source:
                plan.fail("duplicate_user_id", f"User id {entry.id} appears twice in users.")
                continue
            source[entry.id] = entry
        return cls(plan, source, by_username, by_email, overrides)

    def label(self, source_id: int) -> str:
        entry = self._source_users.get(source_id)
        if entry is None:
            return f"user id {source_id}"
        return f"{entry.username!r} (id {source_id})"

    def _target(self, value: str) -> User | None:
        candidate = value.strip()
        if not candidate:
            return None
        return self._by_username.get(candidate) or self._by_email.get(candidate.lower())

    def resolve(self, source_id: int) -> int | None:
        if source_id in self._cache:
            return self._cache[source_id]
        entry = self._source_users.get(source_id)
        target: User | None = None
        override_key: str | None = None
        keys = [str(source_id)]
        if entry is not None:
            keys.append(entry.username)
            if entry.email:
                keys.append(entry.email)
        for key in keys:
            if key in self._overrides:
                override_key = key
                break
        if override_key is not None:
            target = self._target(self._overrides[override_key])
            if target is None and override_key not in self._warned_overrides:
                self._warned_overrides.add(override_key)
                self._plan.warn(
                    "user_map_unresolved",
                    f"user_map entry {override_key!r} does not name a member of the "
                    "target workspace; the default matching policy applies.",
                )
        if target is None and entry is not None:
            target = self._by_username.get(entry.username)
            if target is None and entry.email:
                target = self._by_email.get(entry.email.lower())
        resolved = target.id if target is not None else None
        self._cache[source_id] = resolved
        if resolved is not None:
            self._plan.user_by_source_id[source_id] = resolved
        return resolved


#: Longer keys are treated as corrupt and renormalised (the ordering scheme
#: only grows fractions logarithmically; anything past this is hostile).
MAX_POSITION_KEY_LENGTH = 256


def _is_valid_position_key(key: str) -> bool:
    if (
        len(key) < KEY_WIDTH
        or len(key) > MAX_POSITION_KEY_LENGTH
        or any(character not in ALPHABET for character in key)
    ):
        return False
    fraction = key[KEY_WIDTH:]
    return not fraction or fraction[-1] != ALPHABET[0]


def _renormalise(keys: list[str]) -> list[str]:
    """Fresh strictly increasing keys for one ordered group."""
    result: list[str] = []
    previous: str | None = None
    for _ in keys:
        current = initial_key() if previous is None else key_between(previous, None)
        result.append(current)
        previous = current
    return result


def _parse_semver(value: str) -> tuple[int, int, int] | None:
    match = _SEMVER.match(value.strip())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _parse_user_map(raw: str | None) -> dict[str, str]:
    if raw is None or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise AppError(
            "import_invalid_user_map",
            "user_map is not valid JSON.",
            422,
            fields={"user_map": ["Send a JSON object mapping source users to target users."]},
        ) from None
    if not isinstance(data, dict):
        raise AppError(
            "import_invalid_user_map",
            "user_map must be a JSON object.",
            422,
            fields={"user_map": ["Send a JSON object mapping source users to target users."]},
        )
    mapping: dict[str, str] = {}
    for key, value in data.items():
        if not isinstance(value, str):
            raise AppError(
                "import_invalid_user_map",
                "user_map values must be target usernames or emails.",
                422,
                fields={"user_map": [f"Entry {key!r} must map to a string."]},
            )
        mapping[str(key)] = value
    return mapping


def _reject_json_constant(value: str) -> None:
    """Reject NaN/Infinity, which Python's json accepts but JSON does not."""
    raise ValueError(f"{value} is not valid JSON")


def _check_archive_values(data: object) -> None:
    """Reject values the database cannot store, before any planning.

    Iterative on purpose: a hostile archive must not be able to recurse the
    checker itself. Postgres text is UTF-8 (no NUL, no lone surrogates) and
    both the editor walk and the JSONB bind recurse, so nesting is bounded.
    Non-finite floats are rejected here too: json.loads turns an exponent
    overflow such as 1e999 into inf without calling parse_constant, and JSONB
    cannot store it.
    """
    stack: list[tuple[object, int]] = [(data, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > MAX_ARCHIVE_DEPTH:
            raise AppError(
                "import_invalid",
                "The import file is nested too deeply.",
                422,
                fields={"file": ["The archive exceeds the supported nesting depth."]},
            )
        if isinstance(current, str):
            if _UNSTORABLE_TEXT.search(current):
                raise AppError(
                    "import_invalid",
                    "The import file contains text that cannot be stored.",
                    422,
                    fields={
                        "file": ["Remove NUL characters and invalid Unicode from the archive."]
                    },
                )
        elif isinstance(current, float) and not math.isfinite(current):
            # json.loads maps 1e999 (and NaN/Infinity via parse_constant) to a
            # non-finite float; asyncpg would bind it into JSONB and Postgres
            # would reject it after a dry run reported the archive as valid.
            raise AppError(
                "import_invalid",
                "The import file contains a number that cannot be stored.",
                422,
                fields={"file": ["Remove NaN, Infinity or overflowing numbers from the archive."]},
            )
        elif isinstance(current, dict):
            for key, value in current.items():
                stack.append((key, depth + 1))
                stack.append((value, depth + 1))
        elif isinstance(current, list):
            for value in current:
                stack.append((value, depth + 1))


def _parse_payload(content: bytes) -> ProjectImportFile:
    if not content:
        raise AppError(
            "import_invalid_json",
            "The import file is empty.",
            422,
            fields={"file": ["Upload a JSON project export."]},
        )
    try:
        text = content.decode("utf-8-sig")
        data = json.loads(text, parse_constant=_reject_json_constant)
    except ValueError, RecursionError:
        # UnicodeDecodeError and JSONDecodeError are ValueErrors; the huge-int
        # digit limit and deeply nested documents land here too.
        raise AppError(
            "import_invalid_json",
            "The import file is not valid UTF-8 JSON.",
            422,
            fields={"file": ["Upload the JSON export produced by Dispatch."]},
        ) from None
    _check_archive_values(data)
    try:
        return ProjectImportFile.model_validate(data)
    except RecursionError:
        raise AppError(
            "import_invalid",
            "The import file is nested too deeply.",
            422,
            fields={"file": ["The archive exceeds the supported nesting depth."]},
        ) from None
    except ValidationError as exc:
        raw_version = data.get("format_version") if isinstance(data, dict) else None
        parsed_version = _parse_semver(raw_version) if isinstance(raw_version, str) else None
        if parsed_version is not None and parsed_version[0] > FORMAT_MAJOR:
            # A newer-major archive can change shape; report the version
            # problem instead of a pile of field errors.
            raise AppError(
                "format_version_unsupported",
                f"format_version {raw_version} is newer than this Dispatch supports "
                f"(major {FORMAT_MAJOR}); upgrade Dispatch and retry.",
                422,
                fields={"format_version": ["Import an archive from a supported version."]},
            ) from None
        fields: dict[str, list[str]] = {}
        for index, error in enumerate(exc.errors()):
            if index >= MAX_ERRORS:
                fields.setdefault("file", []).append("Further field errors were omitted.")
                break
            path = ".".join(str(part) for part in error["loc"]) or "file"
            fields.setdefault(path, []).append(str(error["msg"]))
        raise AppError(
            "import_invalid",
            "The import file does not match the archive format.",
            422,
            fields=fields,
        ) from None


def _check_version(plan: ImportPlan) -> bool:
    version = plan.payload.format_version
    if version is None or not version.strip():
        plan.fail(
            "format_version_missing",
            "The file has no format_version; re-export it with a current Dispatch "
            "version (old exports are not supported).",
        )
        return False
    parsed = _parse_semver(version)
    if parsed is None:
        plan.fail(
            "format_version_invalid",
            f"format_version {version!r} is not a semantic version.",
        )
        return False
    major = parsed[0]
    if major > FORMAT_MAJOR:
        plan.fail(
            "format_version_unsupported",
            f"format_version {version} is newer than this Dispatch supports "
            f"(major {FORMAT_MAJOR}); upgrade Dispatch and retry.",
        )
        return False
    if major < FORMAT_MAJOR:
        plan.warn(
            "format_version_older",
            f"format_version {version} is older than {FORMAT_MAJOR}.x; importing "
            "on a best-effort basis.",
        )
    return True


def _check_item_caps(plan: ImportPlan) -> bool:
    payload = plan.payload
    limits = (
        ("statuses", len(payload.statuses), MAX_STATUSES),
        ("boards", len(payload.boards), MAX_BOARDS),
        ("tasks", len(payload.tasks), MAX_TASKS),
        ("comments", len(payload.comments), MAX_COMMENTS),
        ("time_entries", len(payload.time_entries), MAX_TIME_ENTRIES),
        ("users", len(payload.users), MAX_USERS),
        (
            "attachments",
            sum(len(task.attachments) for task in payload.tasks),
            MAX_ATTACHMENTS,
        ),
        # Distinct tags, not references: the cap bounds tag rows while the
        # task and byte caps bound the links.
        ("tags", len({tag.id for task in payload.tasks for tag in task.tags}), MAX_TAGS),
    )
    ok = True
    for name, count, cap in limits:
        if count > cap:
            plan.fail("import_too_large", f"The archive has {count} {name}; the limit is {cap}.")
            ok = False
    return ok


async def _unique_key_prefix(db: AsyncSession, workspace_id: int, source: str) -> str:
    """Reuse the source prefix when free, else derive a numeric-suffix one.

    Policy: the exported prefix is kept verbatim when free in the target
    workspace (so importing into another workspace keeps task keys); on a
    collision the shortest free suffix 2, 3, ... is appended (trimming the
    base to the 5-character limit), so a same-workspace round trip yields
    DSP2, DSP3, ... instead of failing.
    """
    taken = set(
        (
            await db.scalars(select(Project.key_prefix).where(Project.workspace_id == workspace_id))
        ).all()
    )
    base = re.sub(r"[^0-9A-Z]", "", (source or "").strip().upper())[:5]
    if len(base) < 2:
        base = (base + "PRJ")[:5]
    if base not in taken:
        return base
    for number in range(2, 10_000):
        suffix = str(number)
        candidate = base[: 5 - len(suffix)] + suffix if len(suffix) < 5 else suffix[-5:]
        if len(candidate) >= 2 and candidate not in taken:
            return candidate
    raise conflict("import_conflict", "No free project key prefix could be derived.")


def _plan_project(plan: ImportPlan) -> None:
    source = plan.payload.project
    name = source.name.strip()
    if not name:
        plan.fail("invalid_project_name", "The exported project has an empty name.")
        name = "Imported project"
    if len(name) > 150:
        plan.warn(
            "project_name_truncated",
            "Project name was longer than 150 characters and was truncated.",
        )
        name = name[:150]
    plan.project_name = name
    plan.project_description = source.description
    plan.project_is_archived = source.is_archived


async def _plan_project_identity(db: AsyncSession, workspace: Workspace, plan: ImportPlan) -> None:
    plan.project_slug = await unique_project_slug(db, workspace.id, slugify(plan.project_name))
    source_key = plan.payload.source_project_key or plan.payload.project.key_prefix
    plan.project_key_prefix = await _unique_key_prefix(db, workspace.id, source_key)
    if not re.fullmatch(KEY_PREFIX_PATTERN, plan.project_key_prefix):
        plan.fail(
            "invalid_key_prefix",
            f"Could not derive a valid project key prefix from {source_key!r}.",
        )


def _plan_statuses(plan: ImportPlan) -> None:
    prepared: list[StatusPlan] = []
    names: set[str] = set()
    seen_ids: set[int] = set()
    for status in plan.payload.statuses:
        if status.id in seen_ids:
            plan.fail("duplicate_status_id", f"Status id {status.id} appears twice.")
            continue
        seen_ids.add(status.id)
        name = status.name.strip()
        if name in names:
            plan.fail("duplicate_status_name", f"Status name {name!r} appears twice.")
            continue
        names.add(name)
        if len(name) > 100 or not name:
            plan.fail("invalid_status_name", f"Status name {status.name!r} is invalid.")
            continue
        if status.wip_limit is not None and (status.wip_limit < 0 or status.wip_limit > INT32_MAX):
            plan.fail(
                "invalid_status_wip_limit",
                f"Status {name!r} has a wip_limit outside the supported range.",
            )
        if status.color is not None and len(status.color) > 20:
            plan.fail(
                "invalid_status_color",
                f"Status {name!r} has a colour longer than 20 characters.",
            )
        prepared.append(
            StatusPlan(
                source=status,
                name=name,
                color=status.color,
                category=status.category,
                wip_limit=status.wip_limit,
                position_key=status.position_key,
                is_default=status.is_default,
            )
        )
    if not prepared:
        plan.fail("missing_statuses", "The archive contains no usable statuses.")
        return

    keys = [status.position_key for status in prepared]
    if len(set(keys)) != len(keys) or not all(_is_valid_position_key(key) for key in keys):
        ordered = sorted(
            prepared,
            key=lambda status: (
                status.position_key if _is_valid_position_key(status.position_key) else "",
                status.source.id,
            ),
        )
        for status_plan, key in zip(ordered, _renormalise(keys), strict=True):
            status_plan.position_key = key
        plan.warn(
            "status_positions_renormalised",
            "Duplicate or invalid status position keys were renormalised.",
        )

    defaults = [status for status in prepared if status.is_default]
    if len(defaults) != 1:
        ordered = sorted(prepared, key=lambda status: (status.position_key, status.source.id))
        for candidate in prepared:
            candidate.is_default = candidate is ordered[0]
        plan.warn(
            "status_default_repaired",
            "The archive did not have exactly one default status; the first status "
            "in board order is now the default.",
        )
    plan.statuses = prepared
    plan.status_by_source_id = {status.source.id: status for status in prepared}


def _plan_boards(plan: ImportPlan) -> None:
    prepared: list[BoardPlan] = []
    names: set[str] = set()
    seen_ids: set[int] = set()
    for board in plan.payload.boards:
        if board.id in seen_ids:
            plan.fail("duplicate_board_id", f"Board id {board.id} appears twice.")
            continue
        seen_ids.add(board.id)
        name = board.name.strip()
        if len(name) > 150 or not name:
            plan.fail("invalid_board_name", f"Board name {board.name!r} is invalid.")
            continue
        if name in names:
            plan.warn("duplicate_board_name", f"Board name {name!r} appears twice.")
        names.add(name)
        prepared.append(BoardPlan(source=board, name=name, is_default=board.is_default))
    if not prepared:
        plan.warn("board_created", "The archive had no boards; a default 'Board' was created.")
        prepared.append(BoardPlan(source=None, name="Board", is_default=True))
    defaults = [board for board in prepared if board.is_default]
    if len(defaults) != 1:
        for board_plan in prepared:
            board_plan.is_default = board_plan is prepared[0]
        plan.warn(
            "board_default_repaired",
            "The archive did not have exactly one default board; the first board is "
            "now the default.",
        )
    plan.boards = prepared
    plan.board_by_source_id = {
        board.source.id: board for board in prepared if board.source is not None
    }


def _plan_tags(plan: ImportPlan, existing: dict[str, Tag], workspace_id: int) -> None:
    by_name = dict(existing)
    warned_colors: set[str] = set()
    for task in plan.payload.tasks:
        for tag in task.tags:
            name = tag.name.strip()
            if not name or len(name) > 50:
                plan.fail("invalid_tag_name", f"Tag name {tag.name!r} is invalid.")
                continue
            if tag.color is not None and len(tag.color) > 20:
                plan.fail("invalid_tag_color", f"Tag {name!r} has an invalid colour.")
                continue
            previous = plan.tag_by_source_id.get(tag.id)
            if previous is not None:
                if previous.name != name:
                    plan.fail(
                        "tag_id_conflict",
                        f"Tag id {tag.id} is exported as both {previous.name!r} and {name!r}.",
                    )
                continue
            target = by_name.get(name)
            if target is None:
                target = Tag(workspace_id=workspace_id, name=name, color=tag.color)
                by_name[name] = target
                plan.new_tags.append(target)
            else:
                if target.id is not None:
                    plan.reused_tag_ids.add(target.id)
                if (
                    target.color is not None
                    and tag.color is not None
                    and target.color != tag.color
                    and name not in warned_colors
                ):
                    warned_colors.add(name)
                    plan.warn(
                        "tag_color_mismatch",
                        f"Tag {name!r} already exists with a different colour; the "
                        "existing colour was kept.",
                    )
            plan.tag_by_source_id[tag.id] = target


def _task_status(plan: ImportPlan, task: ExportTaskRead) -> StatusPlan | None:
    status = plan.status_by_source_id.get(task.status_id)
    if status is not None:
        if task.status.name != status.name:
            plan.warn(
                "status_name_mismatch",
                f"Task {task.key} references status id {task.status_id} but embeds the "
                f"name {task.status.name!r}; the id mapping wins.",
            )
        return status
    by_name = next(
        (candidate for candidate in plan.statuses if candidate.name == task.status.name),
        None,
    )
    if by_name is not None:
        plan.warn(
            "status_matched_by_name",
            f"Task {task.key} references an unknown status id; {by_name.name!r} was "
            "matched by name.",
        )
        return by_name
    plan.fail(
        "unknown_status",
        f"Task {task.key} references status id {task.status_id} ({task.status.name!r}) "
        "which is not in the archive.",
    )
    return plan.statuses[0] if plan.statuses else None


def _task_board(plan: ImportPlan, task: ExportTaskRead) -> BoardPlan | None:
    if task.board_id is None:
        # Normal creation always resolves a board; a boardless task would be
        # invisible on every board view, so repair it to the default board.
        default = next((candidate for candidate in plan.boards if candidate.is_default), None)
        if default is not None:
            plan.warn(
                "board_missing_repaired",
                f"Task {task.key} has no board; the default board is used.",
            )
        return default
    board = plan.board_by_source_id.get(task.board_id)
    if board is not None:
        return board
    repaired = next((candidate for candidate in plan.boards if candidate.source is None), None)
    if repaired is not None:
        plan.warn(
            "board_reference_repaired",
            f"Task {task.key} references unknown board id {task.board_id}; the "
            "created default board is used.",
        )
        return repaired
    plan.fail(
        "unknown_board",
        f"Task {task.key} references board id {task.board_id} which is not in the archive.",
    )
    return None


def _plan_tasks(plan: ImportPlan, resolver: _UserResolver, caller_id: int) -> None:
    numbers: set[int] = set()
    keys: set[str] = set()
    for task in plan.payload.tasks:
        if task.id in plan.task_by_source_id:
            plan.fail("duplicate_task_id", f"Task id {task.id} appears twice.")
            continue
        key = task.key.strip()
        if not key:
            plan.fail("invalid_task_key", f"Task id {task.id} has an empty key.")
            continue
        if key in keys:
            plan.fail("duplicate_task_key", f"Task key {key!r} appears twice.")
            continue
        keys.add(key)
        if task.task_number < 1 or task.task_number >= INT32_MAX:
            # The next_number sequence is a 32-bit column too, so the largest
            # storable task number is one below the 32-bit maximum.
            plan.fail(
                "invalid_task_number",
                f"Task {key} has task_number outside 1..{INT32_MAX - 1}.",
            )
        if task.task_number in numbers:
            plan.fail("duplicate_task_number", f"Task number {task.task_number} appears twice.")
        numbers.add(task.task_number)
        title = task.title.strip()
        if not title or len(title) > 500:
            plan.fail("invalid_task_title", f"Task {key} has an invalid title.")
            title = title[:500] or key
        if task.estimate is not None and (task.estimate < 0 or task.estimate > INT32_MAX):
            plan.fail(
                "invalid_task_estimate",
                f"Task {key} has an estimate outside the supported range.",
            )
        if task.version > INT32_MAX:
            plan.fail(
                "invalid_task_version",
                f"Task {key} has a version outside the supported range.",
            )
        if task.is_milestone and task.due_date is None:
            plan.warn(
                "milestone_due_date_missing",
                f"Task {key}: milestones require a due date; the milestone flag was dropped.",
            )

        status = _task_status(plan, task)
        if status is None:
            continue
        board = _task_board(plan, task)

        description_text = ""
        if task.description_json is not None:
            try:
                description_text = derive_text(task.description_json)
            except ValueError, RecursionError:
                plan.fail(
                    "invalid_editor_json",
                    f"Task {key} has an invalid description_json document.",
                )

        assignee_ids: list[int] = []
        for entry in task.assignees:
            target_id = resolver.resolve(entry.user_id)
            if target_id is None:
                plan.warn(
                    "assignee_dropped",
                    f"Task {key}: assignee {resolver.label(entry.user_id)} is not a "
                    "member of the target workspace; the reference was dropped.",
                )
            elif target_id not in assignee_ids:
                assignee_ids.append(target_id)
        assignee_id: int | None = None
        if task.assignee_id is not None:
            assignee_id = resolver.resolve(task.assignee_id)
            if assignee_id is None:
                plan.warn(
                    "assignee_dropped",
                    f"Task {key}: assignee {resolver.label(task.assignee_id)} is not a "
                    "member of the target workspace; the reference was dropped.",
                )
        # The legacy field stays the primary; an archive without assignees[]
        # (pre-E17) keeps exactly its old single assignment.
        if assignee_id is not None and assignee_id not in assignee_ids:
            assignee_ids.append(assignee_id)
        if assignee_id is None and assignee_ids:
            archived_primary = next(
                (entry.user_id for entry in task.assignees if entry.is_primary), None
            )
            resolved_primary = (
                resolver.resolve(archived_primary) if archived_primary is not None else None
            )
            assignee_id = resolved_primary if resolved_primary in assignee_ids else assignee_ids[0]
        creator_id = resolver.resolve(task.creator_id) if task.creator_id else None
        if creator_id is None:
            creator_id = caller_id
            plan.warn(
                "creator_fallback",
                f"Task {key}: creator {resolver.label(task.creator_id)} is not a member "
                "of the target workspace; the importing user is recorded instead.",
            )

        watcher_ids: list[int] = []
        for source_id in task.watcher_ids:
            target_id = resolver.resolve(source_id)
            if target_id is None:
                plan.warn(
                    "watcher_dropped",
                    f"Task {key}: watcher {resolver.label(source_id)} is not a member of "
                    "the target workspace; the reference was dropped.",
                )
            elif target_id not in watcher_ids:
                watcher_ids.append(target_id)
        plan.watcher_count += len(watcher_ids)

        approval = task.approval
        approval_approvers: list[tuple[int, ExportTaskApprovalApproverRead]] = []
        approval_requested_by_id: int | None = None
        approval_decided_by_id: int | None = None
        if approval is not None:
            for approval_entry in approval.approvers:
                target_id = resolver.resolve(approval_entry.user_id)
                if target_id is None:
                    plan.warn(
                        "approval_approver_dropped",
                        f"Task {key}: approver {resolver.label(approval_entry.user_id)} is "
                        "not a member of the target workspace; the reference was dropped.",
                    )
                elif target_id not in [user_id for user_id, _ in approval_approvers]:
                    approval_approvers.append((target_id, approval_entry))
            if approval.requested_by_id is not None:
                approval_requested_by_id = resolver.resolve(approval.requested_by_id)
            if approval.decided_by_id is not None:
                approval_decided_by_id = resolver.resolve(approval.decided_by_id)
            if not approval_approvers:
                plan.warn(
                    "approval_dropped",
                    f"Task {key}: no approver could be mapped to the target workspace; "
                    "the approval was not restored.",
                )
                approval = None

        tags: list[Tag] = []
        for tag in task.tags:
            target = plan.tag_by_source_id.get(tag.id)
            if target is not None and target not in tags:
                tags.append(target)

        task_plan = TaskPlan(
            source=task,
            status=status,
            board=board,
            title=title,
            description_text=description_text,
            position_key=task.position_key,
            creator_id=creator_id,
            assignee_id=assignee_id,
            assignee_ids=assignee_ids,
            watcher_ids=watcher_ids,
            tags=tags,
            approval=approval,
            approval_approvers=approval_approvers,
            approval_requested_by_id=approval_requested_by_id,
            approval_decided_by_id=approval_decided_by_id,
        )
        plan.tasks.append(task_plan)
        plan.task_by_source_id[task.id] = task_plan
        plan.task_by_source_key[key] = task_plan

    for task_plan in plan.tasks:
        parent_id = task_plan.source.parent_task_id
        if parent_id is None:
            continue
        parent = plan.task_by_source_id.get(parent_id)
        if parent is None:
            plan.fail(
                "unknown_parent",
                f"Task {task_plan.source.key} references parent id {parent_id} which is "
                "not in the archive.",
            )
            continue
        if parent.source.parent_task_id is not None:
            plan.fail(
                "subtask_depth",
                f"Task {task_plan.source.key} is a subtask of subtask "
                f"{parent.source.key}; only depth 1 is supported.",
            )
            continue
        task_plan.parent = parent

    plan.next_task_number = max(numbers, default=0) + 1
    _renormalise_task_positions(plan)


def _renormalise_task_positions(plan: ImportPlan) -> None:
    groups: dict[int, list[TaskPlan]] = {}
    for task in plan.tasks:
        groups.setdefault(id(task.status), []).append(task)
    for group in groups.values():
        keys = [task.position_key for task in group]
        if len(set(keys)) == len(keys) and all(_is_valid_position_key(key) for key in keys):
            continue
        ordered = sorted(
            group,
            key=lambda task: (
                task.position_key if _is_valid_position_key(task.position_key) else "",
                task.source.task_number,
                task.source.id,
            ),
        )
        for task, key in zip(ordered, _renormalise(keys), strict=True):
            task.position_key = key
        plan.warn(
            "position_keys_renormalised",
            "Duplicate or invalid task position keys were renormalised per status column.",
        )


def _plan_comments(plan: ImportPlan, resolver: _UserResolver, caller_id: int) -> None:
    for comment in plan.payload.comments:
        if comment.id in plan.comment_by_source_id:
            plan.fail("duplicate_comment_id", f"Comment id {comment.id} appears twice.")
            continue
        task = plan.task_by_source_id.get(comment.task_id)
        if task is None:
            plan.fail(
                "unknown_task",
                f"Comment {comment.id} references task id {comment.task_id} which is "
                "not in the archive.",
            )
            continue
        body_text = ""
        if comment.body_json is not None:
            try:
                body_text = derive_text(comment.body_json)
            except ValueError, RecursionError:
                plan.fail(
                    "invalid_editor_json",
                    f"Comment {comment.id} has an invalid body_json document.",
                )
                continue
        author_id = resolver.resolve(comment.author_id) if comment.author_id else None
        if author_id is None:
            author_id = caller_id
            plan.warn(
                "comment_author_fallback",
                f"Comment {comment.id}: author {resolver.label(comment.author_id)} is not "
                "a member of the target workspace; the importing user is recorded instead.",
            )
        comment_plan = CommentPlan(
            source=comment, task=task, author_id=author_id, body_text=body_text
        )
        plan.comments.append(comment_plan)
        plan.comment_by_source_id[comment.id] = comment_plan
    _plan_comment_metadata(plan, resolver)


def _plan_comment_metadata(plan: ImportPlan, resolver: _UserResolver) -> None:
    """Second pass: replies, resolution, reactions and mentions.

    Parents may appear after their replies in the archive, so this runs once
    every comment plan exists. Optional references that cannot be resolved are
    dropped with a warning (never a fallback to the importing user): a bogus
    reaction or mention must not attribute itself to someone else.
    """
    for comment_plan in plan.comments:
        source = comment_plan.source
        if source.parent_comment_id is not None:
            parent = plan.comment_by_source_id.get(source.parent_comment_id)
            if parent is None:
                plan.warn(
                    "comment_parent_missing",
                    f"Comment {source.id}: parent comment {source.parent_comment_id} "
                    "is not in the archive; imported as a top-level comment.",
                )
            elif parent is comment_plan or parent.parent is not None:
                plan.warn(
                    "comment_parent_invalid",
                    f"Comment {source.id}: parent {source.parent_comment_id} is not a "
                    "top-level comment; imported as a top-level comment.",
                )
            else:
                comment_plan.parent = parent
        if source.resolved_at is not None:
            comment_plan.resolved_at = source.resolved_at
            if source.resolved_by_id is not None:
                resolved_by = resolver.resolve(source.resolved_by_id)
                if resolved_by is None:
                    plan.warn(
                        "comment_resolver_dropped",
                        f"Comment {source.id}: resolver "
                        f"{resolver.label(source.resolved_by_id)} is not a member of the "
                        "target workspace; the resolution keeps its timestamp without an actor.",
                    )
                comment_plan.resolved_by_id = resolved_by
        seen_reactions: set[tuple[int, str]] = set()
        for reaction in source.reactions:
            user_id = resolver.resolve(reaction.user_id)
            emoji = reaction.emoji.strip()
            if user_id is None:
                plan.warn(
                    "comment_reaction_user_dropped",
                    f"Comment {source.id}: reaction by "
                    f"{resolver.label(reaction.user_id)} was dropped (not a target member).",
                )
                continue
            if not emoji or len(emoji) > 32 or "/" in emoji:
                plan.warn(
                    "comment_reaction_invalid",
                    f"Comment {source.id}: reaction {reaction.emoji!r} was dropped "
                    "(reactions are 1-32 characters without '/').",
                )
                continue
            if (user_id, emoji) in seen_reactions:
                continue
            if len(seen_reactions) >= MAX_REACTIONS_PER_COMMENT:
                plan.warn(
                    "comment_reaction_limit",
                    f"Comment {source.id}: reactions beyond "
                    f"{MAX_REACTIONS_PER_COMMENT} were dropped.",
                )
                break
            seen_reactions.add((user_id, emoji))
            comment_plan.reactions.append((user_id, emoji))
        seen_mentions: set[int] = set()
        for source_user_id in source.mentioned_user_ids:
            if source_user_id in seen_mentions:
                continue
            seen_mentions.add(source_user_id)
            user_id = resolver.resolve(source_user_id)
            if user_id is None:
                plan.warn(
                    "comment_mention_user_dropped",
                    f"Comment {source.id}: mention of "
                    f"{resolver.label(source_user_id)} was dropped (not a target member).",
                )
                continue
            if len(comment_plan.mentioned_user_ids) >= MAX_MENTIONS_PER_COMMENT:
                plan.warn(
                    "comment_mention_limit",
                    f"Comment {source.id}: mentions beyond {MAX_MENTIONS_PER_COMMENT} "
                    "were dropped.",
                )
                break
            if user_id not in comment_plan.mentioned_user_ids:
                comment_plan.mentioned_user_ids.append(user_id)


def _plan_attachments(plan: ImportPlan, resolver: _UserResolver, caller_id: int) -> None:
    per_task: dict[int, int] = {}
    reported_limit: set[int] = set()
    for task in plan.payload.tasks:
        task_plan = plan.task_by_source_id.get(task.id)
        for attachment in task.attachments:
            if attachment.id in plan.attachment_by_source_id:
                plan.fail(
                    "duplicate_attachment_id", f"Attachment id {attachment.id} appears twice."
                )
                continue
            if task_plan is None:
                plan.fail(
                    "unknown_task",
                    f"Attachment {attachment.id} belongs to an unknown task id {task.id}.",
                )
                continue
            count = per_task.get(task.id, 0)
            per_task[task.id] = count + 1
            if count >= MAX_ATTACHMENTS_PER_TASK:
                if task.id not in reported_limit:
                    reported_limit.add(task.id)
                    plan.fail(
                        "attachment_limit",
                        f"Task {task.key} has more than {MAX_ATTACHMENTS_PER_TASK} attachments.",
                    )
                continue
            if attachment.task_id != task.id:
                plan.fail(
                    "attachment_task_mismatch",
                    f"Attachment {attachment.id} is listed under task id {task.id} but "
                    f"declares task id {attachment.task_id}.",
                )
                continue
            comment_plan: CommentPlan | None = None
            if attachment.comment_id is not None:
                comment_plan = plan.comment_by_source_id.get(attachment.comment_id)
                if comment_plan is None:
                    plan.fail(
                        "unknown_comment",
                        f"Attachment {attachment.id} references comment id "
                        f"{attachment.comment_id} which is not in the archive.",
                    )
                    continue
                if comment_plan.task is not task_plan:
                    plan.fail(
                        "attachment_comment_task_mismatch",
                        f"Attachment {attachment.id} references a comment on a different task.",
                    )
                    continue
            filename = attachment.filename.strip()
            if not filename or len(filename) > 255:
                plan.fail(
                    "invalid_attachment_filename",
                    f"Attachment {attachment.id} has an invalid filename.",
                )
                continue
            if not attachment.content_type.strip() or len(attachment.content_type) > 100:
                plan.fail(
                    "invalid_attachment_content_type",
                    f"Attachment {attachment.id} has an invalid content type.",
                )
                continue
            if attachment.size_bytes < 0 or attachment.size_bytes > INT64_MAX:
                plan.fail(
                    "invalid_attachment_size",
                    f"Attachment {attachment.id} has a size outside the supported range.",
                )
                continue
            if not _SHA256.match(attachment.sha256):
                plan.fail(
                    "invalid_attachment_sha256",
                    f"Attachment {attachment.id} has an invalid sha256.",
                )
                continue
            uploaded_by = resolver.resolve(attachment.uploaded_by)
            if uploaded_by is None:
                uploaded_by = caller_id
                plan.warn(
                    "attachment_uploader_fallback",
                    f"Attachment {attachment.id}: uploader "
                    f"{resolver.label(attachment.uploaded_by)} is not a member of the "
                    "target workspace; the importing user is recorded instead.",
                )
            attachment_plan = AttachmentPlan(
                source=attachment,
                task=task_plan,
                comment=comment_plan,
                uploaded_by=uploaded_by,
            )
            plan.attachments.append(attachment_plan)
            plan.attachment_by_source_id[attachment.id] = attachment_plan
    if plan.attachments:
        plan.warn(
            "attachment_binaries_excluded",
            "Attachment files are not part of the archive; metadata rows were imported "
            "without stored files.",
        )


def _reaches(edges: dict[int, set[int]], start: int, target: int) -> bool:
    """Whether *target* is reachable from *start* (iterative, cycle-safe)."""
    stack = [start]
    seen: set[int] = set()
    while stack:
        node = stack.pop()
        if node == target:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(edges.get(node, ()))
    return False


def _plan_relations(plan: ImportPlan) -> None:
    seen: set[tuple[int, int, str]] = set()
    blocks_edges: dict[int, set[int]] = {}
    for task in plan.tasks:
        for relation in task.source.relations:
            other = plan.task_by_source_id.get(relation.other_task_id)
            by_key = plan.task_by_source_key.get(relation.other_key)
            if other is not None and by_key is not None and other is not by_key:
                plan.fail(
                    "relation_target_mismatch",
                    f"Task {task.source.key}: relation {relation.id} names task id "
                    f"{relation.other_task_id} and key {relation.other_key!r} that "
                    "differ.",
                )
                continue
            other = other or by_key
            if other is None:
                plan.fail(
                    "unknown_relation_target",
                    f"Task {task.source.key}: relation {relation.id} targets "
                    f"{relation.other_key!r} which is not in the archive.",
                )
                continue
            if other is task:
                plan.fail(
                    "self_relation",
                    f"Task {task.source.key} has a relation to itself.",
                )
                continue
            if relation.direction == "blocks":
                canonical = (task.source.id, other.source.id, "blocks")
            elif relation.direction == "blocked_by":
                canonical = (other.source.id, task.source.id, "blocks")
            else:
                low, high = sorted((task.source.id, other.source.id))
                canonical = (low, high, "related")
            if canonical in seen:
                continue
            seen.add(canonical)
            if canonical[2] == "blocks":
                # Store the canonical direction (blocker -> blocked), not the
                # direction the archive happened to list first: a "blocked_by"
                # entry on the blocked task must not be stored as "blocks".
                # Pre-EAB-94 archives could contain cycles; keep the imported
                # graph acyclic by skipping (and warning about) a closing edge.
                blocker, blocked = canonical[0], canonical[1]
                if _reaches(blocks_edges, blocked, blocker):
                    plan.warn(
                        "relation_cycle_skipped",
                        f"Relation {blocker} -> {blocked} would create a dependency cycle; "
                        "it was skipped.",
                    )
                    continue
                blocks_edges.setdefault(blocker, set()).add(blocked)
                plan.relations.append(
                    RelationPlan(
                        task=plan.task_by_source_id[blocker],
                        other=plan.task_by_source_id[blocked],
                        relation="blocks",
                    )
                )
            else:
                plan.relations.append(RelationPlan(task=task, other=other, relation="related"))


def _plan_time_entries(plan: ImportPlan, resolver: _UserResolver, caller_id: int) -> None:
    """Plan completed archive time entries (privacy-safe preservation).

    Running timers are ephemeral and skipped. Missing tasks are skipped with
    a warning; unresolved users fall back to the importing caller (like other
    required references) with a warning. Each user's workspace week is capped
    at the same limit the live API enforces.
    """
    max_date = date.max - timedelta(days=7)
    warned_users: set[int] = set()
    week_counts: dict[tuple[int, date], int] = {}
    for entry in plan.payload.time_entries:
        task = plan.task_by_source_id.get(entry.task_id)
        if task is None:
            plan.warn(
                "time_entry_task_missing",
                f"Time entry {entry.id} references task {entry.task_id} not in the "
                "archive; skipped.",
            )
            continue
        if entry.work_date > max_date:
            plan.warn(
                "time_entry_invalid",
                f"Time entry {entry.id} has an out-of-range work_date; skipped.",
            )
            continue
        if not 1 <= entry.duration_seconds <= MAX_ENTRY_SECONDS:
            plan.warn(
                "time_entry_invalid",
                f"Time entry {entry.id} has an invalid duration; skipped.",
            )
            continue
        if entry.started_at is None and entry.ended_at is not None:
            plan.warn(
                "time_entry_invalid",
                f"Time entry {entry.id} has an end time without a start; skipped.",
            )
            continue
        if entry.started_at is not None:
            if entry.ended_at is None:
                plan.warn(
                    "time_entry_running_skipped",
                    f"Time entry {entry.id} is a running timer; running timers are not archived.",
                )
                continue
            if entry.ended_at <= entry.started_at:
                plan.warn(
                    "time_entry_invalid",
                    f"Time entry {entry.id} ends before it starts; skipped.",
                )
                continue
        resolved = resolver.resolve(entry.user_id)
        if resolved is None:
            if entry.user_id not in warned_users:
                warned_users.add(entry.user_id)
                plan.warn(
                    "time_entry_user_fallback",
                    f"Time entry user {resolver.label(entry.user_id)} was not found in "
                    "the target workspace; entries fall back to the importing caller.",
                )
            resolved = caller_id
        week_key = (resolved, monday_of(entry.work_date))
        if week_counts.get(week_key, 0) >= MAX_WEEK_ENTRIES:
            plan.warn(
                "time_entry_week_limit",
                f"Time entries for user {resolved} in week {week_key[1].isoformat()} "
                f"exceed {MAX_WEEK_ENTRIES}; extra entries were skipped.",
            )
            continue
        week_counts[week_key] = week_counts.get(week_key, 0) + 1
        te_plan = TimeEntryPlan(source=entry, task=task, user_id=resolved)
        plan.time_entries.append(te_plan)
        plan.time_entry_by_source_id[entry.id] = te_plan


async def _plan_import(
    db: AsyncSession,
    workspace: Workspace,
    caller: User,
    payload: ProjectImportFile,
    overrides: dict[str, str],
) -> ImportPlan:
    plan = ImportPlan(payload=payload)
    _plan_project(plan)
    if not _check_version(plan):
        return plan
    if not _check_item_caps(plan):
        return plan
    await _plan_project_identity(db, workspace, plan)
    existing_tags = {
        tag.name: tag
        for tag in (
            await db.scalars(select(Tag).where(Tag.workspace_id == workspace.id).order_by(Tag.id))
        ).all()
    }
    resolver = await _UserResolver.load(db, workspace.id, payload.users, overrides, plan)
    _plan_statuses(plan)
    _plan_boards(plan)
    _plan_tags(plan, existing_tags, workspace.id)
    _plan_tasks(plan, resolver, caller.id)
    _plan_comments(plan, resolver, caller.id)
    _plan_attachments(plan, resolver, caller.id)
    _plan_relations(plan)
    _plan_time_entries(plan, resolver, caller.id)
    if any(user_id != caller.id for user_id in plan.user_by_source_id.values()):
        plan.warn(
            "project_access_not_granted",
            "Some imported references point at other users; project membership is "
            "not imported, and a reference does not grant access to the project.",
        )
    return plan


def _result(
    plan: ImportPlan,
    *,
    dry_run: bool,
    project: ProjectRead | None = None,
    source: str = DEFAULT_IMPORT_SOURCE,
    mapping: dict[str, str] | None = None,
) -> ProjectImportRead:
    return ProjectImportRead(
        dry_run=dry_run,
        valid=not plan.errors,
        project=project,
        counts=plan.counts(),
        warnings=plan.warnings,
        errors=plan.errors,
        id_map=plan.id_map(),
        source=source,
        mapping=mapping or {},
    )


def _raise_invalid(plan: ImportPlan) -> None:
    details = [
        f"{error.code}{f' (row {error.row})' if error.row is not None else ''}: {error.message}"
        for error in plan.errors[:50]
    ]
    raise AppError(
        "import_invalid",
        "The import file is invalid; nothing was imported.",
        422,
        fields={"file": details} if details else None,
    )


async def _apply_import(
    db: AsyncSession, workspace: Workspace, caller: User, plan: ImportPlan
) -> Project:
    project = Project(
        workspace_id=workspace.id,
        name=plan.project_name,
        slug=plan.project_slug,
        key_prefix=plan.project_key_prefix,
        description=plan.project_description,
        is_archived=plan.project_is_archived,
        dependency_enforcement=plan.payload.project.dependency_enforcement,
    )
    db.add(project)
    await db.flush()
    db.add(ProjectMember(project_id=project.id, user_id=caller.id, role="owner"))
    db.add(ProjectTaskSequence(project_id=project.id, next_number=plan.next_task_number))
    for status in plan.statuses:
        status_row = TaskStatus(
            project_id=project.id,
            name=status.name,
            color=status.color,
            position_key=status.position_key,
            category=status.category,
            wip_limit=status.wip_limit,
            is_default=status.is_default,
        )
        db.add(status_row)
        status.row = status_row
    for board in plan.boards:
        board_row = Board(project_id=project.id, name=board.name, is_default=board.is_default)
        db.add(board_row)
        board.row = board_row
    for tag in plan.new_tags:
        db.add(tag)
    await db.flush()

    for task in plan.tasks:
        assert task.status.row is not None  # planned and flushed above
        task_row = Task(
            project_id=project.id,
            workspace_id=workspace.id,
            board_id=task.board.row.id if task.board is not None and task.board.row else None,
            status_id=task.status.row.id,
            parent_task_id=None,
            task_number=task.source.task_number,
            title=task.title,
            description_json=task.source.description_json,
            description_text=task.description_text,
            priority=task.source.priority,
            assignee_id=task.assignee_id,
            creator_id=task.creator_id,
            due_date=task.source.due_date,
            start_date=task.source.start_date,
            estimate=task.source.estimate,
            completed_at=task.source.completed_at,
            position_key=task.position_key,
            version=max(1, task.source.version),
            custom_fields=task.source.custom_fields,
            # The API invariant: a milestone always has a due date. The plan
            # warns and the flag is dropped for a legacy/foreign archive that
            # violates it, so the imported row stays patchable.
            is_milestone=task.source.is_milestone and task.source.due_date is not None,
            created_at=task.source.created_at,
            updated_at=task.source.updated_at,
        )
        db.add(task_row)
        task.row = task_row
    await db.flush()
    for task in plan.tasks:
        if task.parent is not None and task.row is not None and task.parent.row is not None:
            task.row.parent_task_id = task.parent.row.id
    await db.flush()

    for task in plan.tasks:
        assert task.row is not None
        for user_id in task.assignee_ids:
            db.add(
                TaskAssignee(
                    task_id=task.row.id,
                    user_id=user_id,
                    is_primary=user_id == task.assignee_id,
                )
            )
        for tag in task.tags:
            if tag.id is not None:
                db.add(TaskTag(task_id=task.row.id, tag_id=tag.id))
        for user_id in task.watcher_ids:
            db.add(TaskWatcher(task_id=task.row.id, user_id=user_id))
        if task.approval is not None and task.approval_approvers:
            approval_row = TaskApproval(
                task_id=task.row.id,
                state=task.approval.state,
                policy=task.approval.policy,
                round=max(1, task.approval.round),
                requested_by_id=task.approval_requested_by_id,
                requested_at=task.approval.requested_at,
                decided_by_id=task.approval_decided_by_id,
                decided_at=task.approval.decided_at,
                decision_note=task.approval.decision_note,
            )
            db.add(approval_row)
            await db.flush()
            for user_id, source_entry in task.approval_approvers:
                db.add(
                    TaskApprovalApprover(
                        approval_id=approval_row.id,
                        user_id=user_id,
                        decision=source_entry.decision,
                        decided_at=source_entry.decided_at,
                        decision_note=source_entry.decision_note,
                    )
                )
    for relation in plan.relations:
        assert relation.task.row is not None and relation.other.row is not None
        db.add(
            TaskRelation(
                task_id=relation.task.row.id,
                related_task_id=relation.other.row.id,
                relation=relation.relation,
            )
        )

    # Parents before replies, flushing between the two groups: a reply's
    # parent_comment_id needs the parent row's generated id, which only exists
    # after its INSERT.
    comment_groups = (
        [comment for comment in plan.comments if comment.parent is None],
        [comment for comment in plan.comments if comment.parent is not None],
    )
    for group in comment_groups:
        for comment in group:
            assert comment.task.row is not None
            parent_row = comment.parent.row if comment.parent is not None else None
            comment_row = Comment(
                task_id=comment.task.row.id,
                author_id=comment.author_id,
                parent_comment_id=parent_row.id if parent_row is not None else None,
                body_json=comment.source.body_json,
                body_text=comment.body_text,
                edited_at=comment.source.edited_at,
                resolved_at=comment.resolved_at,
                resolved_by_id=comment.resolved_by_id,
                created_at=comment.source.created_at,
                updated_at=comment.source.updated_at,
            )
            db.add(comment_row)
            comment.row = comment_row
        await db.flush()

    for comment in plan.comments:
        assert comment.row is not None
        for user_id, emoji in comment.reactions:
            db.add(CommentReaction(comment_id=comment.row.id, user_id=user_id, emoji=emoji))
        for user_id in comment.mentioned_user_ids:
            db.add(CommentMention(comment_id=comment.row.id, user_id=user_id))

    for time_entry in plan.time_entries:
        assert time_entry.task.row is not None
        entry_row = TimeEntry(
            workspace_id=workspace.id,
            project_id=project.id,
            task_id=time_entry.task.row.id,
            user_id=time_entry.user_id,
            work_date=time_entry.source.work_date,
            description=time_entry.source.description,
            billable=time_entry.source.billable,
            started_at=time_entry.source.started_at,
            ended_at=time_entry.source.ended_at,
            duration_seconds=time_entry.source.duration_seconds,
            version=max(1, time_entry.source.version),
            created_at=time_entry.source.created_at,
            updated_at=time_entry.source.updated_at,
        )
        db.add(entry_row)
        time_entry.row = entry_row
    await db.flush()

    for attachment in plan.attachments:
        assert attachment.task.row is not None
        attachment_row = Attachment(
            task_id=attachment.task.row.id,
            comment_id=(
                attachment.comment.row.id
                if attachment.comment is not None and attachment.comment.row is not None
                else None
            ),
            uploaded_by=attachment.uploaded_by,
            filename=attachment.source.filename.strip(),
            content_type=attachment.source.content_type.strip(),
            size_bytes=attachment.source.size_bytes,
            sha256=attachment.source.sha256.lower(),
            storage_key=None,
            created_at=attachment.source.created_at,
            updated_at=attachment.source.updated_at,
        )
        db.add(attachment_row)
        attachment.row = attachment_row
    await db.flush()

    activity_row = await record_activity(
        db,
        workspace_id=workspace.id,
        project_id=project.id,
        task_id=None,
        actor_id=caller.id,
        verb="project.imported",
        changes={
            "source_project_key": plan.payload.source_project_key,
            "format_version": plan.payload.format_version,
            "counts": cast(dict[str, object], plan.counts().model_dump()),
        },
    )
    await db.commit()
    # Realtime consumers see the import event only after the transaction is
    # durable, like every other activity-producing mutation.
    await publish_activity_row(db, activity_row)
    return project


def _seed_source_messages(plan: ImportPlan, parsed: SourceParseResult) -> None:
    """Carry row-level source messages into the plan (row number preserved)."""
    for message in parsed.warnings:
        plan.warn(message.code, message.message, message.row)
    for message in parsed.errors:
        plan.fail(message.code, message.message, message.row)


async def import_project(
    db: AsyncSession,
    caller: User,
    *,
    workspace_id: int,
    content: bytes,
    dry_run: bool,
    user_map: str | None,
    source: str = DEFAULT_IMPORT_SOURCE,
    column_map: str | None = None,
    project_name: str | None = None,
    file_name: str | None = None,
) -> ProjectImportRead:
    """Validate (and optionally apply) one project archive or external export.

    The caller must be a member+ of the target workspace; invisible
    workspaces are 404 and viewers 403 (require_workspace_role). Dry runs
    write nothing and always answer with the report; a real import with
    errors is a 422 import_invalid problem and a real import succeeds or
    rolls back completely.

    ``source`` is the native ``dispatch`` archive by default. Every other
    source is translated into the same archive envelope by
    ``app.services.import_sources`` first, so validation, user mapping, the
    dry-run report, atomicity and rollback are identical for all of them.
    """
    workspace, _role = await require_workspace_role(db, caller, workspace_id, "member")
    if len(content) > MAX_IMPORT_BYTES:
        raise AppError(
            "file_too_large",
            f"The import file exceeds the {MAX_IMPORT_BYTES // (1024 * 1024)} MiB limit.",
            413,
        )
    overrides = _parse_user_map(user_map)
    chosen = (source or DEFAULT_IMPORT_SOURCE).strip().lower()
    if chosen not in IMPORT_SOURCES:
        raise AppError(
            "import_invalid_source",
            f"source {source!r} is not supported.",
            422,
            fields={"source": ["Use one of: " + ", ".join(IMPORT_SOURCES) + "."]},
        )
    if chosen == "auto":
        chosen = detect_import_source(file_name, content)
    spec = get_import_source_spec(chosen)
    if spec is None:
        raise AppError(
            "import_invalid_source",
            f"source {source!r} is not supported.",
            422,
            fields={"source": ["Use one of: " + ", ".join(IMPORT_SOURCES) + "."]},
        )
    if spec.capabilities.is_native_archive:
        if column_map is not None or project_name is not None:
            raise AppError(
                "import_invalid_source_options",
                "column_map and project_name only apply to external import sources.",
                422,
                fields={
                    "source": ["Remove the external-source options or pick a CSV/JSON source."]
                },
            )
        payload = _parse_payload(content)
        parsed: SourceParseResult | None = None
    else:
        if column_map is not None and not spec.capabilities.supports_column_map:
            supported = [
                s.id for s in list_import_source_specs() if s.capabilities.supports_column_map
            ]
            if len(supported) > 1:
                supported_text = ", ".join(supported[:-1]) + " or " + supported[-1]
            else:
                supported_text = supported[0] if supported else ""
            raise AppError(
                "import_invalid_source_options",
                "column_map only applies to CSV-based sources.",
                422,
                fields={"column_map": [f"Use column_map with {supported_text}."]},
            )
        parsed = parse_import_source(
            chosen,
            content,
            caller=caller,
            column_map=column_map,
            project_name=project_name,
            file_name=file_name,
        )
        payload = parsed.payload
        chosen = parsed.source
    plan = await _plan_import(db, workspace, caller, payload, overrides)
    if parsed is not None:
        _seed_source_messages(plan, parsed)
    mapping = parsed.mapping if parsed is not None else None
    if plan.errors or dry_run:
        if plan.errors and not dry_run:
            _raise_invalid(plan)
        return _result(plan, dry_run=True, source=chosen, mapping=mapping)
    try:
        project = await _apply_import(db, workspace, caller, plan)
    except IntegrityError:
        await db.rollback()
        raise conflict(
            "import_conflict",
            "The import collided with concurrent changes; retry the import.",
        ) from None
    except BaseException:
        await db.rollback()
        raise
    return _result(
        plan,
        dry_run=False,
        project=project_read(project, "owner"),
        source=chosen,
        mapping=mapping,
    )

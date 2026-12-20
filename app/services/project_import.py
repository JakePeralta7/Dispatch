"""Project import service: parse, validate, map and apply an archive.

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
import re
from dataclasses import dataclass, field
from typing import cast

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.editor_text import derive_text
from app.errors import AppError, conflict
from app.models import (
    Attachment,
    Board,
    Comment,
    Project,
    ProjectMember,
    ProjectTaskSequence,
    Tag,
    Task,
    TaskRelation,
    TaskStatus,
    TaskTag,
    TaskWatcher,
    User,
    Workspace,
    WorkspaceMember,
)
from app.models.workspace import KEY_PREFIX_PATTERN
from app.ordering import ALPHABET, KEY_WIDTH, initial_key, key_between
from app.schemas.boards import BoardRead
from app.schemas.export import (
    FORMAT_MAJOR,
    ExportAttachmentRead,
    ExportCommentRead,
    ExportTaskRead,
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
from app.services.slugs import slugify, unique_project_slug

#: The router streams the multipart file through this byte cap.
MAX_IMPORT_BYTES = 10 * 1024 * 1024

#: Item caps: an archive larger than these is rejected before mapping.
MAX_STATUSES = 100
MAX_BOARDS = 100
MAX_TASKS = 10_000
MAX_COMMENTS = 50_000
MAX_ATTACHMENTS = 50_000
MAX_TAGS = 5_000
MAX_USERS = 10_000

#: Reports stay bounded even for a hostile archive.
MAX_WARNINGS = 200
MAX_ERRORS = 200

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
    watcher_ids: list[int]
    tags: list[Tag]
    parent: TaskPlan | None = None
    row: Task | None = None


@dataclass
class CommentPlan:
    source: ExportCommentRead
    task: TaskPlan
    author_id: int
    body_text: str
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
    new_tags: list[Tag] = field(default_factory=list)
    reused_tag_ids: set[int] = field(default_factory=set)
    tag_by_source_id: dict[int, Tag] = field(default_factory=dict)
    task_by_source_id: dict[int, TaskPlan] = field(default_factory=dict)
    task_by_source_key: dict[str, TaskPlan] = field(default_factory=dict)
    status_by_source_id: dict[int, StatusPlan] = field(default_factory=dict)
    board_by_source_id: dict[int, BoardPlan] = field(default_factory=dict)
    comment_by_source_id: dict[int, CommentPlan] = field(default_factory=dict)
    attachment_by_source_id: dict[int, AttachmentPlan] = field(default_factory=dict)
    user_by_source_id: dict[int, int] = field(default_factory=dict)
    watcher_count: int = 0
    warnings: list[ImportMessage] = field(default_factory=list)
    errors: list[ImportMessage] = field(default_factory=list)
    _seen_warnings: set[tuple[str, str]] = field(default_factory=set)
    _warnings_truncated: bool = False
    _errors_truncated: bool = False

    def warn(self, code: str, message: str) -> None:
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
        self.warnings.append(ImportMessage(code=code, message=message))

    def fail(self, code: str, message: str) -> None:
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
        self.errors.append(ImportMessage(code=code, message=message))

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
        data = json.loads(text)
    except ValueError, RecursionError:
        # UnicodeDecodeError and JSONDecodeError are ValueErrors; the huge-int
        # digit limit and deeply nested documents land here too.
        raise AppError(
            "import_invalid_json",
            "The import file is not valid UTF-8 JSON.",
            422,
            fields={"file": ["Upload the JSON export produced by Dispatch."]},
        ) from None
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
        fields: dict[str, list[str]] = {}
        for error in exc.errors():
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
        ("users", len(payload.users), MAX_USERS),
        (
            "attachments",
            sum(len(task.attachments) for task in payload.tasks),
            MAX_ATTACHMENTS,
        ),
        ("tags", sum(len(task.tags) for task in payload.tasks), MAX_TAGS),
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
    for status in plan.payload.statuses:
        if status.id in plan.status_by_source_id:
            plan.fail("duplicate_status_id", f"Status id {status.id} appears twice.")
            continue
        if status.name in names:
            plan.fail("duplicate_status_name", f"Status name {status.name!r} appears twice.")
            continue
        names.add(status.name)
        if len(status.name) > 100 or not status.name.strip():
            plan.fail("invalid_status_name", f"Status name {status.name!r} is invalid.")
            continue
        if status.wip_limit is not None and status.wip_limit < 0:
            plan.fail(
                "invalid_status_wip_limit",
                f"Status {status.name!r} has a negative wip_limit.",
            )
        if status.color is not None and len(status.color) > 20:
            plan.fail(
                "invalid_status_color",
                f"Status {status.name!r} has a colour longer than 20 characters.",
            )
        prepared.append(
            StatusPlan(
                source=status,
                name=status.name,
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
    for board in plan.payload.boards:
        if board.id in plan.board_by_source_id:
            plan.fail("duplicate_board_id", f"Board id {board.id} appears twice.")
            continue
        if len(board.name) > 150 or not board.name.strip():
            plan.fail("invalid_board_name", f"Board name {board.name!r} is invalid.")
            continue
        if board.name in names:
            plan.warn("duplicate_board_name", f"Board name {board.name!r} appears twice.")
        names.add(board.name)
        prepared.append(BoardPlan(source=board, name=board.name, is_default=board.is_default))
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
        return None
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
        if task.task_number < 1:
            plan.fail("invalid_task_number", f"Task {key} has task_number < 1.")
        if task.task_number in numbers:
            plan.fail("duplicate_task_number", f"Task number {task.task_number} appears twice.")
        numbers.add(task.task_number)
        title = task.title
        if not title.strip() or len(title) > 500:
            plan.fail("invalid_task_title", f"Task {key} has an invalid title.")
            title = title.strip()[:500] or key
        if task.estimate is not None and task.estimate < 0:
            plan.fail("invalid_task_estimate", f"Task {key} has a negative estimate.")

        status = _task_status(plan, task)
        if status is None:
            continue
        board = _task_board(plan, task)

        description_text = ""
        if task.description_json is not None:
            try:
                description_text = derive_text(task.description_json)
            except ValueError:
                plan.fail(
                    "invalid_editor_json",
                    f"Task {key} has an invalid description_json document.",
                )

        assignee_id: int | None = None
        if task.assignee_id is not None:
            assignee_id = resolver.resolve(task.assignee_id)
            if assignee_id is None:
                plan.warn(
                    "assignee_dropped",
                    f"Task {key}: assignee {resolver.label(task.assignee_id)} is not a "
                    "member of the target workspace; the reference was dropped.",
                )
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
            watcher_ids=watcher_ids,
            tags=tags,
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
            except ValueError:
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


def _plan_attachments(plan: ImportPlan, resolver: _UserResolver, caller_id: int) -> None:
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
            if attachment.size_bytes < 0:
                plan.fail(
                    "invalid_attachment_size",
                    f"Attachment {attachment.id} has a negative size.",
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


def _plan_relations(plan: ImportPlan) -> None:
    seen: set[tuple[int, int, str]] = set()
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
            plan.relations.append(
                RelationPlan(
                    task=task,
                    other=other,
                    relation="blocks" if canonical[2] == "blocks" else "related",
                )
            )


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
    return plan


def _result(
    plan: ImportPlan, *, dry_run: bool, project: ProjectRead | None = None
) -> ProjectImportRead:
    return ProjectImportRead(
        dry_run=dry_run,
        valid=not plan.errors,
        project=project,
        counts=plan.counts(),
        warnings=plan.warnings,
        errors=plan.errors,
        id_map=plan.id_map(),
    )


def _raise_invalid(plan: ImportPlan) -> None:
    details = [f"{error.code}: {error.message}" for error in plan.errors[:50]]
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
        for tag in task.tags:
            if tag.id is not None:
                db.add(TaskTag(task_id=task.row.id, tag_id=tag.id))
        for user_id in task.watcher_ids:
            db.add(TaskWatcher(task_id=task.row.id, user_id=user_id))
    for relation in plan.relations:
        assert relation.task.row is not None and relation.other.row is not None
        db.add(
            TaskRelation(
                task_id=relation.task.row.id,
                related_task_id=relation.other.row.id,
                relation=relation.relation,
            )
        )

    for comment in plan.comments:
        assert comment.task.row is not None
        comment_row = Comment(
            task_id=comment.task.row.id,
            author_id=comment.author_id,
            body_json=comment.source.body_json,
            body_text=comment.body_text,
            edited_at=comment.source.edited_at,
            created_at=comment.source.created_at,
            updated_at=comment.source.updated_at,
        )
        db.add(comment_row)
        comment.row = comment_row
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

    await record_activity(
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
    return project


async def import_project(
    db: AsyncSession,
    caller: User,
    *,
    workspace_id: int,
    content: bytes,
    dry_run: bool,
    user_map: str | None,
) -> ProjectImportRead:
    """Validate (and optionally apply) one project archive.

    The caller must be a member+ of the target workspace; invisible
    workspaces are 404 and viewers 403 (require_workspace_role). Dry runs
    write nothing and always answer with the report; a real import with
    errors is a 422 import_invalid problem and a real import succeeds or
    rolls back completely.
    """
    workspace, _role = await require_workspace_role(db, caller, workspace_id, "member")
    if len(content) > MAX_IMPORT_BYTES:
        raise AppError(
            "file_too_large",
            f"The import file exceeds the {MAX_IMPORT_BYTES // (1024 * 1024)} MiB limit.",
            413,
        )
    overrides = _parse_user_map(user_map)
    payload = _parse_payload(content)
    plan = await _plan_import(db, workspace, caller, payload, overrides)
    if plan.errors or dry_run:
        if plan.errors and not dry_run:
            _raise_invalid(plan)
        return _result(plan, dry_run=True)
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
    )

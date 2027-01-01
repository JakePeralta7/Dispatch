"""Convert external task-manager exports into a Dispatch project archive.

The archive-import pipeline (``app.services.project_import``) already owns
validation, user mapping, dry runs and the atomic insert. This module only
translates a source file into the same versioned ``ProjectImportFile``
envelope, so every source (generic CSV, Asana/Monday/Jira CSV exports, Trello
JSON and Monday XLSX) reuses that pipeline unchanged.

Column mapping is target-oriented: ``column_map`` is a JSON object mapping a
Dispatch field (``title``, ``status``, ``assignee``, ...) to the source column
header. ``custom_fields`` maps source headers to custom-field names. Without an
explicit map, headers are matched against the alias table below; unknown
columns fall back to custom fields only for the Monday preset (its columns are
user-defined) and for headers that look like Jira/Asana custom fields.

Row-level problems never abort the whole file: each one is reported with its
1-based data row number (the header is row 1) as a warning or error on the
result, and the dry-run report shows them. A file with errors is rejected by
the pipeline before anything is written.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from app import __version__
from app.models import User, utcnow
from app.ordering import initial_key, key_between
from app.schemas.boards import BoardRead
from app.schemas.export import (
    ExportCommentRead,
    ExportTaskRead,
    ExportUserRead,
    ImportMessage,
    ProjectImportFile,
)
from app.schemas.projects import ProjectRead
from app.schemas.statuses import StatusRead, StatusSummary
from app.schemas.tasks import TagRead, TaskPriority
from app.vocabularies import StatusCategory

#: Row caps mirror the archive pipeline's item caps; a source with more rows
#: stops parsing and reports one error instead of building an unbounded plan.
MAX_SOURCE_ROWS = 10_000

#: XLSX is a zip of XML uploaded by a workspace member: bound the archive
#: before decompressing anything (zip bomb defence) and cap each entry.
MAX_XLSX_ENTRIES = 128
MAX_XLSX_ENTRY_BYTES = 32 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_XLSX_COMPRESSED_BYTES = 64 * 1024 * 1024
MAX_XLSX_COMPRESSION_RATIO = 100
#: Ratios below this absolute size are noise (a tiny XML compresses well).
_XLSX_RATIO_FLOOR_BYTES = 1024 * 1024

#: XML declarations that enable entity expansion. XLSX producers never emit
#: a DTD, so rejecting it outright is safe and closes the billion-laughs path.
_FORBIDDEN_XML = (b"<!doctype", b"<!entity")

_MAX_TITLE = 500
_MAX_STATUS_NAME = 100
_MAX_BOARD_NAME = 150
_MAX_TAG_NAME = 50

#: Targets a column_map may name. ``custom_fields`` is the one nested target.
MAPPING_TARGETS = (
    "title",
    "description",
    "status",
    "priority",
    "assignee",
    "assignee_email",
    "assignee_username",
    "creator",
    "due_date",
    "start_date",
    "estimate",
    "tags",
    "parent_key",
    "task_key",
    "section",
    "comment",
    "created_at",
    "updated_at",
    "completed_at",
)

# Fixed order: the first target that claims a header wins, so a header named
# both "status" and "section" is a status, not a board.
_ALIASES: dict[str, tuple[str, ...]] = {
    "title": ("title", "name", "task", "task name", "summary", "card", "subject", "item"),
    "description": ("description", "notes", "note", "details", "body", "content"),
    "status": ("status", "state", "stage", "column", "list"),
    "priority": ("priority", "importance"),
    "assignee_email": ("assignee email", "email"),
    "assignee_username": ("assignee username", "assignee user", "assignee handle"),
    "assignee": (
        "assignee",
        "owner",
        "assigned to",
        "assigned",
        "person",
        "members",
        "team member",
    ),
    "creator": ("creator", "reporter", "created by", "author", "requested by"),
    "due_date": ("due", "due date", "deadline", "date"),
    "start_date": ("start", "start date"),
    "estimate": ("estimate", "points", "story points", "effort", "time estimate"),
    "tags": ("tags", "labels", "label"),
    "parent_key": (
        "parent",
        "parent key",
        "parent task",
        "parent task id",
        "parent key",
        "parent issue",
        "epic",
        "epic link",
    ),
    "task_key": ("key", "task key", "task id", "issue key", "issue id", "id", "card id"),
    "section": ("section", "section/column", "group", "sprint", "milestone"),
    "comment": ("comment", "comments", "updates", "latest comment"),
    "created_at": ("created at", "created", "created date", "date created"),
    "updated_at": ("last modified", "updated", "modified", "updated at", "last updated"),
    "completed_at": ("completed at", "completed", "closed at", "done at", "date completed"),
}


@dataclass(frozen=True)
class ImportSourceCapabilities:
    """What an import source supports (drives API validation and the UI)."""

    supports_column_map: bool = False
    supports_project_name: bool = False
    supports_header_mapping: bool = False
    is_native_archive: bool = False


@dataclass(frozen=True)
class ImportSourcePresets:
    """Per-source tabular preset rules (tags, ignored headers, custom fields)."""

    extra_tag_aliases: tuple[str, ...] = ()
    ignored_headers: frozenset[str] = frozenset()
    unknown_headers_as_custom: bool = False
    xlsx: bool = False


@dataclass
class ImportSourceSpec:
    """One in-repo import source definition.

    ``detect`` recognises an uploaded file for ``source=auto`` (``None`` means
    the source never auto-detects). ``parse`` translates the file into an
    archive (``None`` for the native Dispatch archive, which is parsed by the
    archive pipeline in ``app.services.project_import``). ``aliases`` are the
    per-source header alias overrides; ``presets`` carries the remaining
    tabular preset rules.
    """

    id: str
    kind: str
    label: str
    short: str
    accept: str
    extensions: tuple[str, ...]
    hint: str
    capabilities: ImportSourceCapabilities
    aliases: dict[str, tuple[str, ...]] = field(default_factory=dict)
    presets: ImportSourcePresets = field(default_factory=ImportSourcePresets)
    detect: Callable[[str | None, bytes], bool] | None = None
    parse: Callable[..., SourceParseResult] | None = None
    auto_detect_priority: int | None = None


def _detect_dispatch(file_name: str | None, content: bytes) -> bool:
    suffix = Path(file_name or "").suffix.lower()
    if content[:4] == b"PK\x03\x04":
        return False
    if suffix == ".json" or content.lstrip()[:1] in (b"{", b"["):
        try:
            data = json.loads(content.decode("utf-8-sig"))
        except ValueError, UnicodeDecodeError, RecursionError:
            return True
        return not (isinstance(data, dict) and ("cards" in data or "lists" in data))
    return False


def _detect_trello(file_name: str | None, content: bytes) -> bool:
    suffix = Path(file_name or "").suffix.lower()
    if content[:4] == b"PK\x03\x04":
        return False
    if suffix == ".json" or content.lstrip()[:1] in (b"{", b"["):
        try:
            data = json.loads(content.decode("utf-8-sig"))
        except ValueError, UnicodeDecodeError, RecursionError:
            return False
        return isinstance(data, dict) and ("cards" in data or "lists" in data)
    return False


def _detect_monday(_file_name: str | None, content: bytes) -> bool:
    return content[:4] == b"PK\x03\x04"


def _detect_csv(_file_name: str | None, _content: bytes) -> bool:
    # CSV is the fallback for non-JSON, non-zip uploads (the auto-detect
    # order keeps it last among real detectors).
    return True


def _make_trello_parser(spec: ImportSourceSpec):
    def _parse(
        content: bytes,
        *,
        caller: User,
        column_map: str | None = None,
        project_name: str | None = None,
        file_name: str | None = None,
    ) -> SourceParseResult:
        name = _project_name(project_name, file_name, spec.id)
        prefix = _prefix_from_name(name)
        try:
            data = json.loads(content.decode("utf-8-sig"))
        except ValueError, UnicodeDecodeError, RecursionError:
            raise _invalid(
                f"The {spec.label} is not valid UTF-8 JSON.",
                f"Upload the {spec.label} file.",
            ) from None
        if not isinstance(data, dict):
            raise _invalid(
                f"The {spec.label} must be a JSON object.",
                f"Upload the {spec.label} file.",
            )
        return _translate_trello(
            data,
            caller=caller,
            project_name=name,
            prefix=prefix,
            source=spec.id,
        )

    return _parse


def _parse_tabular_spec(
    spec: ImportSourceSpec,
    content: bytes,
    *,
    caller: User,
    column_map: str | None = None,
    project_name: str | None = None,
    file_name: str | None = None,
) -> SourceParseResult:
    name = _project_name(project_name, file_name, spec.id)
    prefix = _prefix_from_name(name)
    probe = _ArchiveBuilder(caller, project_name=name, prefix=prefix, description=None)
    if spec.presets.xlsx and content[:4] == b"PK\x03\x04":
        headers, rows = _read_xlsx_rows(content, probe)
    else:
        headers, rows = _read_csv_rows(content, probe)
    mapping, custom = _resolve_mapping(headers, spec, column_map)
    extra_tags = _resolve_extra_tags(headers, spec)
    result = _translate_table(
        source=spec.id,
        rows=rows,
        mapping=mapping,
        custom=custom,
        extra_tags=extra_tags,
        caller=caller,
        project_name=name,
        prefix=prefix,
        description=None,
    )
    # The probe only collected decode-level warnings before the real builder
    # existed; carry them over so encoding fallbacks are never lost.
    result.warnings = probe.warnings + result.warnings
    result.errors = probe.errors + result.errors
    return result


def _make_tabular_parser(spec: ImportSourceSpec):
    def _parse(
        content: bytes,
        *,
        caller: User,
        column_map: str | None = None,
        project_name: str | None = None,
        file_name: str | None = None,
    ) -> SourceParseResult:
        return _parse_tabular_spec(
            spec,
            content,
            caller=caller,
            column_map=column_map,
            project_name=project_name,
            file_name=file_name,
        )

    return _parse


_DISPATCH_SPEC = ImportSourceSpec(
    id="dispatch",
    kind="archive",
    label="Dispatch JSON export",
    short="Dispatch JSON exports (.json)",
    accept=".json,application/json",
    extensions=(".json",),
    hint="The versioned .json archive from a Dispatch project export",
    capabilities=ImportSourceCapabilities(is_native_archive=True),
    detect=_detect_dispatch,
    parse=None,
    auto_detect_priority=2,
)

_CSV_SPEC = ImportSourceSpec(
    id="csv",
    kind="tabular",
    label="CSV (map columns)",
    short="CSV files (.csv)",
    accept=".csv,text/csv",
    extensions=(".csv",),
    hint="Any CSV with a header row; you map its columns before importing",
    capabilities=ImportSourceCapabilities(
        supports_column_map=True,
        supports_project_name=True,
        supports_header_mapping=True,
    ),
    detect=_detect_csv,
    auto_detect_priority=99,
)

_ASANA_SPEC = ImportSourceSpec(
    id="asana",
    kind="tabular",
    label="Asana CSV export",
    short="Asana CSV exports (.csv)",
    accept=".csv,text/csv",
    extensions=(".csv",),
    hint="The CSV downloaded from Asana project export",
    capabilities=ImportSourceCapabilities(
        supports_column_map=True,
        supports_project_name=True,
        supports_header_mapping=True,
    ),
    aliases={"status": ("section/column",)},
)

_MONDAY_SPEC = ImportSourceSpec(
    id="monday",
    kind="tabular",
    label="Monday CSV or Excel export",
    short="Monday CSV/XLSX exports (.csv, .xlsx)",
    accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    extensions=(".csv", ".xlsx"),
    hint="A Monday board export as CSV or XLSX",
    capabilities=ImportSourceCapabilities(
        supports_column_map=True,
        supports_project_name=True,
        supports_header_mapping=True,
    ),
    aliases={"section": ("group",)},
    presets=ImportSourcePresets(
        ignored_headers=frozenset(
            {
                "subitems",
                "subitem",
                "updates",
                "last updated",
                "creation log",
                "item id",
                "item name",
                "group",
            }
        ),
        unknown_headers_as_custom=True,
        xlsx=True,
    ),
    detect=_detect_monday,
    auto_detect_priority=0,
)

_TRELLO_SPEC = ImportSourceSpec(
    id="trello",
    kind="json",
    label="Trello JSON export",
    short="Trello JSON exports (.json)",
    accept=".json,application/json",
    extensions=(".json",),
    hint="The board JSON downloaded from Trello",
    capabilities=ImportSourceCapabilities(supports_project_name=True),
    detect=_detect_trello,
    parse=None,
    auto_detect_priority=1,
)
_TRELLO_SPEC.parse = _make_trello_parser(_TRELLO_SPEC)

_JIRA_SPEC = ImportSourceSpec(
    id="jira",
    kind="tabular",
    label="Jira CSV export",
    short="Jira CSV exports (.csv)",
    accept=".csv,text/csv",
    extensions=(".csv",),
    hint="The CSV from Jira issue search export",
    capabilities=ImportSourceCapabilities(
        supports_column_map=True,
        supports_project_name=True,
        supports_header_mapping=True,
    ),
    aliases={"tags": ("issue type", "component/s", "components")},
    presets=ImportSourcePresets(
        extra_tag_aliases=("issue type", "component/s", "components"),
    ),
)

# Registry order is the UI/default order; auto-detect order is derived below.
_IMPORT_SOURCE_SPECS: tuple[ImportSourceSpec, ...] = (
    _DISPATCH_SPEC,
    _CSV_SPEC,
    _ASANA_SPEC,
    _MONDAY_SPEC,
    _TRELLO_SPEC,
    _JIRA_SPEC,
)

# Bind tabular parsers now that specs exist (they read spec presets/aliases).
for _spec in _IMPORT_SOURCE_SPECS:
    if _spec.parse is None and not _spec.capabilities.is_native_archive:
        _spec.parse = _make_tabular_parser(_spec)

IMPORT_SOURCE_REGISTRY: dict[str, ImportSourceSpec] = {
    spec.id: spec for spec in _IMPORT_SOURCE_SPECS
}

#: The native archive is the endpoint default.
DEFAULT_IMPORT_SOURCE = next(
    (spec.id for spec in _IMPORT_SOURCE_SPECS if spec.capabilities.is_native_archive),
    _IMPORT_SOURCE_SPECS[0].id,
)
#: ``dispatch`` is the native JSON archive (the endpoint default, kept for
#: compatibility); the rest are external sources.
IMPORT_SOURCES = tuple(spec.id for spec in _IMPORT_SOURCE_SPECS) + ("auto",)
#: Column mapping is available for every source whose capabilities allow it.
CSV_SOURCES = tuple(
    spec.id for spec in _IMPORT_SOURCE_SPECS if spec.capabilities.supports_column_map
)

# Auto-detect order is derived from the specs' priority (lowest first; the
# csv fallback runs last and always matches).
_AUTO_DETECT_ORDER: tuple[ImportSourceSpec, ...] = tuple(
    sorted(
        (spec for spec in _IMPORT_SOURCE_SPECS if spec.detect is not None),
        key=lambda spec: (
            spec.auto_detect_priority if spec.auto_detect_priority is not None else 100
        ),
    )
)

#: A CSV header with this prefix is a custom field in Jira/Asana exports.
_CUSTOM_FIELD_PREFIX = re.compile(r"^\s*custom\s*field\s*[:(]?\s*", re.IGNORECASE)

_PRIORITY_ALIASES: dict[str, TaskPriority] = {
    "urgent": "urgent",
    "highest": "urgent",
    "critical": "urgent",
    "blocker": "urgent",
    "p0": "urgent",
    "high": "high",
    "major": "high",
    "p1": "high",
    "medium": "medium",
    "normal": "medium",
    "p2": "medium",
    "low": "low",
    "minor": "low",
    "lowest": "low",
    "trivial": "low",
    "p3": "low",
    "none": "none",
    "no priority": "none",
    "": "none",
}

_DONE_NAMES = frozenset(
    {
        "done",
        "complete",
        "completed",
        "closed",
        "resolved",
        "released",
        "cancelled",
        "canceled",
        "archived",
        "won't do",
        "wont do",
    }
)
_IN_PROGRESS_NAMES = frozenset(
    {
        "in progress",
        "in-progress",
        "doing",
        "in review",
        "review",
        "in development",
        "development",
        "blocked",
        "active",
        "in testing",
        "qa",
    }
)

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%d-%b-%y",
    "%d/%b/%y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)

_TRUTHY = frozenset({"1", "true", "yes", "y", "x", "done", "completed", "closed"})


@dataclass
class SourceParseResult:
    """One translated source: the archive plus the messages and mapping."""

    source: str
    payload: ProjectImportFile
    mapping: dict[str, str] = field(default_factory=dict)
    warnings: list[ImportMessage] = field(default_factory=list)
    errors: list[ImportMessage] = field(default_factory=list)


@dataclass
class _TaskEntry:
    task: ExportTaskRead
    row: int
    parent_key: str | None = None


class _ArchiveBuilder:
    """Assembles one consistent archive from source rows.

    Ids are synthetic but unique inside the archive (the import pipeline
    remaps them): the caller is user 1, statuses/boards/tags are numbered in
    encounter order, and task ids double as task numbers so a source with
    fewer than INT32_MAX rows always respects the planner's integer bounds.
    """

    def __init__(self, caller: User, *, project_name: str, prefix: str, description: str | None):
        self.now = utcnow()
        self.caller = caller
        self.project_name = project_name
        self.prefix = prefix
        self.description = description
        self.statuses: dict[str, StatusRead] = {}
        self.boards: dict[str, BoardRead] = {}
        self.tags: dict[str, TagRead] = {}
        self.users: dict[str, ExportUserRead] = {}
        self.tasks: list[_TaskEntry] = []
        self.comments: list[ExportCommentRead] = []
        self.warnings: list[ImportMessage] = []
        self.errors: list[ImportMessage] = []
        self._user_identities: dict[str, int] = {}
        self._task_by_key: dict[str, _TaskEntry] = {}
        self._task_number = 0
        self._position_by_status: dict[str, str] = {}
        self._attachment_mentions = 0
        caller_id = self._add_user(
            caller.username,
            email=caller.email,
            display_name=caller.display_name,
        )
        assert caller_id is not None
        self.caller_id: int = caller_id

    # -- warnings/errors -------------------------------------------------

    def warn(self, code: str, message: str, row: int | None = None) -> None:
        self.warnings.append(ImportMessage(code=code, message=message, row=row))

    def fail(self, code: str, message: str, row: int | None = None) -> None:
        self.errors.append(ImportMessage(code=code, message=message, row=row))

    # -- entities --------------------------------------------------------

    def _add_user(
        self,
        name: str,
        *,
        email: str | None = None,
        display_name: str | None = None,
    ) -> int | None:
        raw = (name or "").strip()
        address = (email or "").strip()
        if not raw and not address:
            return None
        if not raw:
            raw = address
        identities = [raw.lower()]
        if address:
            identities.append(address.lower())
        for identity in identities:
            existing = self._user_identities.get(identity)
            if existing is not None:
                return existing
        user_id = len(self.users) + 1
        entry = ExportUserRead(
            id=user_id,
            username=raw[:150],
            email=address or (raw if "@" in raw else None),
            display_name=(display_name or raw)[:150],
        )
        self.users[str(user_id)] = entry
        for identity in identities:
            self._user_identities.setdefault(identity, user_id)
        return user_id

    def assignee(self, name: str, email: str | None = None) -> int | None:
        return self._add_user(name, email=email)

    def status(self, name: str | None) -> StatusRead:
        label = (name or "").strip()[:_MAX_STATUS_NAME]
        if not label:
            label = "Todo"
        existing = self.statuses.get(label)
        if existing is not None:
            return existing
        previous = next(reversed(self.statuses.values()), None) if self.statuses else None
        status_id = len(self.statuses) + 1
        entry = StatusRead(
            id=status_id,
            project_id=0,
            name=label,
            color=None,
            position_key=(
                initial_key() if previous is None else key_between(previous.position_key, None)
            ),
            category=_status_category(label),
            wip_limit=None,
            is_default=not self.statuses,
            created_at=self.now,
            updated_at=self.now,
        )
        self.statuses[label] = entry
        return entry

    def board(self, name: str | None) -> BoardRead:
        label = (name or "").strip()[:_MAX_BOARD_NAME]
        if not label:
            label = "Board"
        existing = self.boards.get(label)
        if existing is not None:
            return existing
        entry = BoardRead(
            id=len(self.boards) + 1,
            project_id=0,
            name=label,
            is_default=not self.boards,
            created_at=self.now,
            updated_at=self.now,
        )
        self.boards[label] = entry
        return entry

    def tag(self, name: str) -> TagRead | None:
        label = (name or "").strip()
        if not label:
            return None
        if len(label) > _MAX_TAG_NAME:
            self.warn(
                "tag_name_truncated",
                f"Tag {label[:40]!r}... is longer than {_MAX_TAG_NAME} characters "
                "and was truncated.",
            )
            label = label[:_MAX_TAG_NAME]
        existing = self.tags.get(label)
        if existing is not None:
            return existing
        entry = TagRead(
            id=len(self.tags) + 1,
            workspace_id=0,
            name=label,
            color=None,
            created_at=self.now,
            updated_at=self.now,
        )
        self.tags[label] = entry
        return entry

    def _position(self, status: StatusRead) -> str:
        previous = self._position_by_status.get(status.name)
        key = initial_key() if previous is None else key_between(previous, None)
        self._position_by_status[status.name] = key
        return key

    def task(
        self,
        *,
        row: int,
        title: str,
        status: StatusRead,
        board: BoardRead | None = None,
        description: str | None = None,
        priority: TaskPriority = "none",
        assignee_id: int | None = None,
        creator_id: int | None = None,
        due_date: date | None = None,
        start_date: date | None = None,
        estimate: int | None = None,
        tags: list[TagRead] | None = None,
        custom_fields: dict[str, object] | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        completed_at: datetime | None = None,
        source_key: str | None = None,
        parent_key: str | None = None,
        watcher_ids: list[int] | None = None,
    ) -> _TaskEntry:
        self._task_number += 1
        number = self._task_number
        key = (source_key or f"ROW-{number}").strip()[:200] or f"ROW-{number}"
        if key in self._task_by_key:
            self.warn(
                "row_duplicate_key",
                f"Task key {key!r} appears more than once; the duplicate "
                "was renamed and parent references to it resolve to the first row.",
                row,
            )
            key = f"{key}#{row}"
        title = (title or "").strip()
        if len(title) > _MAX_TITLE:
            self.warn("row_title_truncated", "The title was truncated.", row)
            title = title[:_MAX_TITLE]
        text = description or ""
        if status.category == "done":
            # The status owner stamps completed_at for done categories; an
            # external export often has a Done column but no completion date.
            completed_at = completed_at or updated_at or created_at or self.now
        else:
            completed_at = None
        entry = _TaskEntry(
            row=row,
            parent_key=(parent_key or "").strip() or None,
            task=ExportTaskRead(
                id=number,
                key=key,
                task_number=number,
                project_id=0,
                workspace_id=0,
                board_id=board.id if board is not None else None,
                parent_task_id=None,
                title=title,
                description_json=_document(text),
                description_text=text,
                priority=priority,
                status=_status_summary(status),
                status_id=status.id,
                assignee_id=assignee_id,
                creator_id=creator_id or self.caller_id,
                due_date=due_date,
                start_date=start_date,
                estimate=estimate,
                completed_at=completed_at,
                position_key=self._position(status),
                version=1,
                custom_fields=custom_fields or None,
                attachment_count=0,
                tags=tags or [],
                watcher_ids=watcher_ids or [],
                relations=[],
                attachments=[],
                created_at=created_at or self.now,
                updated_at=updated_at or created_at or self.now,
            ),
        )
        self.tasks.append(entry)
        self._task_by_key[key] = entry
        return entry

    def comment(
        self,
        task: _TaskEntry,
        *,
        author_id: int | None,
        body: str,
        created_at: datetime | None = None,
    ) -> None:
        text = (body or "").strip()
        if not text:
            return
        entry = ExportCommentRead(
            id=len(self.comments) + 1,
            task_id=task.task.id,
            author_id=author_id or self.caller_id,
            body_json=_document(text),
            body_text=text,
            edited_at=None,
            created_at=created_at or self.now,
            updated_at=created_at or self.now,
        )
        self.comments.append(entry)

    def note_attachments(self, count: int) -> None:
        self._attachment_mentions += count

    def build(self) -> SourceParseResult:
        # Parent links resolve after every row exists; the archive keys are the
        # only stable references a CSV row can carry.
        by_title: dict[str, list[_TaskEntry]] = {}
        for entry in self.tasks:
            by_title.setdefault(entry.task.title, []).append(entry)
        for entry in self.tasks:
            if entry.parent_key is None:
                continue
            parent = self._task_by_key.get(entry.parent_key)
            if parent is None:
                candidates = by_title.get(entry.parent_key, [])
                parent = candidates[0] if len(candidates) == 1 else None
            if parent is None:
                # A parent filtered out of the export is common (Jira subtask
                # exports, Trello archived cards): flatten explicitly with a
                # warning instead of failing the whole import.
                self.warn(
                    "row_parent_missing",
                    f"The parent {entry.parent_key!r} does not match any "
                    "imported task key or unique title; the task was imported at "
                    "the top level.",
                    entry.row,
                )
                continue
            if parent is entry:
                self.fail(
                    "row_parent_self",
                    "A task cannot be its own parent.",
                    entry.row,
                )
                continue
            entry.task.parent_task_id = parent.task.id
        if self._attachment_mentions:
            self.warn(
                "attachments_not_imported",
                f"{self._attachment_mentions} attachment reference(s) were skipped: "
                "external exports carry no binaries, and attachment metadata is only "
                "imported from Dispatch archives.",
            )
        if not self.statuses:
            self.status("Todo")
        if not self.boards:
            self.board("Board")
        project = ProjectRead(
            id=0,
            workspace_id=0,
            name=self.project_name,
            slug="",
            key_prefix=self.prefix,
            description=self.description,
            is_archived=False,
            created_at=self.now,
            updated_at=self.now,
            role="member",
        )
        payload = ProjectImportFile(
            project=project,
            statuses=list(self.statuses.values()),
            boards=list(self.boards.values()),
            tasks=[entry.task for entry in self.tasks],
            comments=self.comments,
            format_version="1.0.0",
            exported_at=self.now,
            app_version=__version__,
            source_project_key=self.prefix,
            users=list(self.users.values()),
        )
        return SourceParseResult(
            source="",
            payload=payload,
            warnings=self.warnings,
            errors=self.errors,
        )


def _status_summary(status: StatusRead) -> StatusSummary:
    return StatusSummary(
        id=status.id,
        name=status.name,
        color=status.color,
        position_key=status.position_key,
        category=status.category,
        wip_limit=status.wip_limit,
        is_default=status.is_default,
    )


def _status_category(name: str) -> StatusCategory:
    lowered = name.strip().lower()
    if lowered in _DONE_NAMES:
        return "done"
    if lowered in _IN_PROGRESS_NAMES:
        return "in_progress"
    if "progress" in lowered or "review" in lowered or "doing" in lowered:
        return "in_progress"
    return "todo"


def _document(text: str) -> dict[str, object] | None:
    """A minimal Lexical document (one paragraph per line) for plain text."""
    if not text.strip():
        return None
    paragraphs: list[dict[str, object]] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        children: list[dict[str, object]] = [{"type": "text", "text": line}] if line else []
        paragraphs.append({"type": "paragraph", "children": children})
    return {"root": {"type": "root", "children": paragraphs}}


# ---------------------------------------------------------------------------
# Value parsing
# ---------------------------------------------------------------------------


def _first(value: str) -> str:
    return (value or "").strip()


def parse_priority(value: str, *, row: int, builder: _ArchiveBuilder) -> TaskPriority:
    raw = _first(value).lower()
    mapped = _PRIORITY_ALIASES.get(raw)
    if mapped is not None:
        return mapped
    builder.warn(
        "row_unknown_priority",
        f"The priority {value!r} is not recognised; 'none' was used.",
        row,
    )
    return "none"


def parse_estimate(value: str, *, row: int, builder: _ArchiveBuilder) -> int | None:
    raw = _first(value)
    if not raw:
        return None
    match = re.match(r"^\s*(\d+)", raw)
    if match is None:
        builder.warn(
            "row_invalid_estimate",
            f"The estimate {value!r} is not a number; it was skipped.",
            row,
        )
        return None
    return min(int(match.group(1)), 2**31 - 1)


def parse_date(value: str, *, row: int, field_name: str, builder: _ArchiveBuilder) -> date | None:
    raw = _first(value)
    if not raw:
        return None
    parsed = _try_datetime(raw)
    if parsed is None:
        builder.warn(
            "row_invalid_date",
            f"The {field_name} {value!r} is not a recognised date; it was skipped.",
            row,
        )
        return None
    return parsed.date()


def parse_datetime(
    value: str, *, row: int, field_name: str, builder: _ArchiveBuilder
) -> datetime | None:
    raw = _first(value)
    if not raw:
        return None
    parsed = _try_datetime(raw)
    if parsed is None:
        builder.warn(
            "row_invalid_date",
            f"The {field_name} {value!r} is not a recognised date; it was skipped.",
            row,
        )
        return None
    return parsed


def _try_datetime(raw: str) -> datetime | None:
    candidate = raw.strip()
    try:
        parsed = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
    except ValueError:
        parsed = None
    if parsed is not None:
        return _ensure_utc(parsed)
    for pattern in _DATE_FORMATS:
        try:
            return _ensure_utc(datetime.strptime(candidate, pattern))
        except ValueError:
            continue
    return None


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _truthy(value: str) -> bool:
    raw = _first(value).lower()
    if not raw:
        return False
    if raw in _TRUTHY:
        return True
    if raw in {"0", "false", "no", "n", "open", "todo", "incomplete"}:
        return False
    # Asana's "Completed At" is a timestamp: any parseable date is a yes.
    return _try_datetime(raw) is not None


def _split_tags(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,;|]", value or "") if part.strip()]


# ---------------------------------------------------------------------------
# CSV / XLSX reading
# ---------------------------------------------------------------------------


def _decode_text(content: bytes, builder: _ArchiveBuilder) -> str:
    # Excel's "Unicode Text" export is UTF-16 with a BOM; decoding it as
    # cp1252 would silently produce mojibake headers.
    if content[:2] in (b"\xff\xfe", b"\xfe\xff"):
        builder.warn(
            "encoding_fallback",
            "The file is UTF-16 with a byte-order mark; it was decoded as UTF-16.",
        )
        try:
            return content.decode("utf-16")
        except UnicodeDecodeError:
            raise _invalid(
                "The UTF-16 file is malformed (truncated or odd-length).",
                "Re-export it as UTF-8 CSV.",
            ) from None
    for encoding in ("utf-8-sig", "utf-8"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    builder.warn(
        "encoding_fallback",
        "The file is not UTF-8; it was decoded as Windows-1252.",
    )
    return content.decode("cp1252", errors="replace")


def _read_csv_rows(
    content: bytes, builder: _ArchiveBuilder
) -> tuple[list[str], list[dict[str, str]]]:
    text = _decode_text(content, builder)
    if not text.strip():
        raise _invalid("The import file is empty.", "Upload a CSV export with a header row.")
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    try:
        reader = csv.reader(io.StringIO(text), dialect)
        header_row = next(reader, None)
        if header_row is None:
            raise _invalid("The CSV has no header row.", "Add a header row naming each column.")
        headers = [cell.strip() for cell in header_row]
        seen: set[str] = set()
        for header in headers:
            normalised = _normalise_header(header)
            if not normalised:
                continue
            if normalised in seen:
                raise _invalid(
                    f"The CSV header {header!r} appears more than once.",
                    "Rename duplicate columns so every mapping is unambiguous.",
                )
            seen.add(normalised)
        rows: list[dict[str, str]] = []
        for values in reader:
            if not any(cell.strip() for cell in values):
                continue
            if len(rows) >= MAX_SOURCE_ROWS:
                builder.fail(
                    "too_many_rows",
                    f"The file has more than {MAX_SOURCE_ROWS} data rows; the rest were ignored.",
                )
                break
            rows.append(
                {
                    header: (values[index] if index < len(values) else "")
                    for index, header in enumerate(headers)
                    if header
                }
            )
    except csv.Error as exc:
        raise _invalid(f"The CSV could not be parsed: {exc}", "Fix the malformed CSV.") from None
    return [header for header in headers if header], rows


class _GuardedXmlReader:
    """File wrapper that rejects DTD/entity declarations while streaming."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self._tail = b""

    def _check(self, chunk: bytes) -> bytes:
        if chunk:
            # XML 1.0 forbids NUL, and UTF-16/32 encodes every ASCII markup
            # character with one: rejecting NUL covers BOM-less and
            # declaration-less UTF-16, which a byte-oriented DTD scan (and an
            # expat parser left to auto-detect) would otherwise accept.
            if b"\x00" in chunk:
                raise _invalid(
                    "The Excel XML is not UTF-8 encoded.",
                    "Re-export the sheet as CSV or a plain UTF-8 XLSX.",
                )
            if not self._tail and chunk[:2] in (b"\xff\xfe", b"\xfe\xff"):
                raise _invalid(
                    "The Excel XML is not UTF-8 encoded.",
                    "Re-export the sheet as CSV or a plain UTF-8 XLSX.",
                )
        window = self._tail + chunk.lower()
        for marker in _FORBIDDEN_XML:
            if marker in window:
                raise _invalid(
                    "The Excel file contains an XML DTD or entity declaration.",
                    "Re-export the sheet as CSV or a plain XLSX.",
                )
        longest = max(len(marker) for marker in _FORBIDDEN_XML)
        self._tail = window[-(longest - 1) :]
        return chunk

    def read(self, size: int = -1) -> bytes:
        return self._check(self._stream.read(size))

    def readinto(self, buffer: Any) -> int:
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)

    def close(self) -> None:
        self._stream.close()


def _validate_xlsx_entries(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """Bound entry count, uncompressed size and compression ratio up front."""
    infos = archive.infolist()
    if len(infos) > MAX_XLSX_ENTRIES:
        raise _invalid(
            f"The Excel file has more than {MAX_XLSX_ENTRIES} zip entries.",
            "Re-export a normal single-sheet XLSX or use CSV.",
        )
    entries: dict[str, zipfile.ZipInfo] = {}
    total = 0
    compressed = 0
    for info in infos:
        if info.is_dir():
            continue
        if info.flag_bits & 0x1:
            raise _invalid("The Excel file is encrypted.", "Decrypt it or export the sheet as CSV.")
        total += info.file_size
        compressed += info.compress_size
        if compressed > MAX_XLSX_COMPRESSED_BYTES:
            raise _invalid(
                "The Excel file is larger than the supported upload.",
                f"Keep the workbook under {MAX_XLSX_COMPRESSED_BYTES // (1024 * 1024)} MiB.",
            )
        if info.file_size > MAX_XLSX_ENTRY_BYTES or total > MAX_XLSX_UNCOMPRESSED_BYTES:
            raise _invalid(
                "The Excel file expands beyond the supported size.",
                "Keep the uncompressed workbook under "
                f"{MAX_XLSX_UNCOMPRESSED_BYTES // (1024 * 1024)} MiB.",
            )
        if (
            info.file_size > _XLSX_RATIO_FLOOR_BYTES
            and info.file_size > max(info.compress_size, 1) * MAX_XLSX_COMPRESSION_RATIO
        ):
            raise _invalid(
                "The Excel file has a suspicious compression ratio.",
                "Re-export the sheet as CSV or a plain XLSX.",
            )
        entries[info.filename] = info
    return entries


def _xlsx_row_values(row: ElementTree.Element, shared: list[str]) -> list[str]:
    values: dict[int, str] = {}
    for cell in _elements(row, "c"):
        reference = cell.get("r") or ""
        match = re.match(r"([A-Za-z]+)", reference)
        if match is None:
            continue
        values[_column_index(match.group(1).upper())] = _cell_text(cell, shared)
    width = max(values) + 1 if values else 0
    return [values.get(index, "") for index in range(width)]


def _read_xlsx_rows(
    content: bytes, builder: _ArchiveBuilder
) -> tuple[list[str], list[dict[str, str]]]:
    """Read the first worksheet of an XLSX file with the standard library only.

    Zip entries are bounded (count, uncompressed size, ratio) before anything
    is decompressed, XML carrying a DTD/entity declaration is rejected, and the
    worksheet is parsed incrementally with ``iterparse`` so it is never
    materialised: parsing stops at ``MAX_SOURCE_ROWS``.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise _invalid(
            "The Excel file is not a valid .xlsx archive.", "Re-export it as CSV or XLSX."
        ) from None
    with archive:
        try:
            entries = _validate_xlsx_entries(archive)
            shared: list[str] = []
            if "xl/sharedStrings.xml" in entries:
                with archive.open("xl/sharedStrings.xml") as raw:
                    data = _GuardedXmlReader(raw).read(MAX_XLSX_ENTRY_BYTES + 1)
                if len(data) > MAX_XLSX_ENTRY_BYTES:
                    raise _invalid(
                        "The Excel shared strings exceed the supported size.",
                        "Re-export the sheet as CSV.",
                    )
                # Force UTF-8: the guard above already rejects other
                # encodings, and this stops expat from auto-detecting one.
                root = ElementTree.fromstring(data, parser=ElementTree.XMLParser(encoding="utf-8"))
                for item in _elements(root, "si"):
                    shared.append("".join(node.text or "" for node in _elements(item, "t")))
            worksheets = sorted(
                (name for name in entries if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name)),
                key=_sheet_number,
            )
            if not worksheets:
                raise _invalid(
                    "The Excel file has no worksheet.", "Export a sheet with a header row."
                )
            headers: list[str] = []
            rows: list[dict[str, str]] = []
            with archive.open(worksheets[0]) as raw:
                for _event, element in ElementTree.iterparse(
                    _GuardedXmlReader(raw),
                    events=("end",),
                    parser=ElementTree.XMLParser(encoding="utf-8"),
                ):
                    if element.tag.rsplit("}", 1)[-1] != "row":
                        continue
                    values = _xlsx_row_values(element, shared)
                    element.clear()
                    if not headers:
                        if not any(cell.strip() for cell in values):
                            continue
                        headers = [cell.strip() for cell in values]
                        seen: set[str] = set()
                        for header in headers:
                            normalised = _normalise_header(header)
                            if not normalised:
                                continue
                            if normalised in seen:
                                raise _invalid(
                                    f"The Excel header {header!r} appears more than once.",
                                    "Rename duplicate columns so every mapping is unambiguous.",
                                )
                            seen.add(normalised)
                        continue
                    if not any(cell.strip() for cell in values):
                        continue
                    if len(rows) >= MAX_SOURCE_ROWS:
                        builder.fail(
                            "too_many_rows",
                            f"The file has more than {MAX_SOURCE_ROWS} data rows; "
                            "the rest were ignored.",
                        )
                        break
                    rows.append(
                        {
                            header: (values[index] if index < len(values) else "")
                            for index, header in enumerate(headers)
                            if header
                        }
                    )
            if not headers:
                raise _invalid("The Excel sheet is empty.", "Export a sheet with a header row.")
        except ElementTree.ParseError as exc:
            raise _invalid(
                f"The Excel sheet is not valid XML: {exc}", "Re-export it as CSV or XLSX."
            ) from None
        except (zipfile.BadZipFile, zlib.error, OSError, EOFError, RuntimeError, ValueError) as exc:
            raise _invalid(
                f"The Excel file could not be read: {exc}", "Re-export it as CSV or XLSX."
            ) from None
    return [header for header in headers if header], rows


def _sheet_number(name: str) -> int:
    match = re.search(r"(\d+)", Path(name).stem)
    return int(match.group(1)) if match else 0


def _elements(root: ElementTree.Element, local_name: str) -> list[ElementTree.Element]:
    return [node for node in root.iter() if node.tag.rsplit("}", 1)[-1] == local_name]


def _column_index(letters: str) -> int:
    index = 0
    for letter in letters:
        index = index * 26 + (ord(letter) - ord("A") + 1)
    return index - 1


def _cell_text(cell: ElementTree.Element, shared: list[str]) -> str:
    kind = cell.get("t")
    if kind == "inlineStr":
        return "".join(node.text or "" for node in _elements(cell, "t"))
    value = next((node.text or "" for node in _elements(cell, "v")), "")
    if kind == "s" and value.isdigit() and int(value) < len(shared):
        return shared[int(value)]
    return value


# ---------------------------------------------------------------------------
# Column mapping
# ---------------------------------------------------------------------------


def _normalise_header(header: str) -> str:
    # Underscores and spaces are interchangeable: a Dispatch CSV export writes
    # parent_key/due while a Jira export writes "Parent"/"Due date".
    return re.sub(r"\s+", " ", (header or "").strip().lower().replace("_", " "))


def _normalise_target(target: str) -> str:
    return target.strip().lower().replace("-", "_").replace(" ", "_")


def _parse_column_map(raw: str | None) -> tuple[dict[str, str], dict[str, str]]:
    if raw is None or not raw.strip():
        return {}, {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError, RecursionError:
        raise _invalid(
            "column_map is not valid JSON.",
            'Send a JSON object such as {"title": "Task Name", "status": "State"}.',
        ) from None
    if not isinstance(data, dict):
        raise _invalid("column_map must be a JSON object.", "Map target fields to source headers.")
    mapping: dict[str, str] = {}
    custom: dict[str, str] = {}
    for key, value in data.items():
        target = _normalise_target(str(key))
        if target == "custom_fields":
            if not isinstance(value, dict) or not all(
                isinstance(source, str) and isinstance(field, str)
                for source, field in value.items()
            ):
                raise _invalid(
                    "column_map.custom_fields must map source headers to field names.",
                    'Example: {"custom_fields": {"Story Points": "story_points"}}.',
                )
            custom.update({source: field for source, field in value.items()})
            continue
        if target not in MAPPING_TARGETS:
            raise _invalid(
                f"column_map target {key!r} is not supported.",
                "Supported targets: " + ", ".join(MAPPING_TARGETS) + ", custom_fields.",
            )
        if not isinstance(value, str) or not value.strip():
            raise _invalid(
                f"column_map target {key!r} must name a source column.",
                "Use the exact CSV header text.",
            )
        mapping[target] = value
    return mapping, custom


def _auto_mapping(
    headers: list[str], spec: ImportSourceSpec
) -> tuple[dict[str, str], dict[str, str]]:
    """Best-effort target -> header map from the alias table."""
    by_normalised = {_normalise_header(header): header for header in headers}
    aliases = {target: list(values) for target, values in _ALIASES.items()}
    for target, values in spec.aliases.items():
        aliases.setdefault(target, []).extend(values)
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for target in MAPPING_TARGETS:
        for alias in aliases.get(target, ()):
            header = by_normalised.get(_normalise_header(alias))
            if header is None or header in used:
                continue
            mapping[target] = header
            used.add(header)
            break
    custom: dict[str, str] = {}
    for header in headers:
        if header in used:
            continue
        match = _CUSTOM_FIELD_PREFIX.match(header)
        if match is not None:
            field_name = header[match.end() :].strip().strip(")").strip() or header
            custom[header] = field_name[:100]
            continue
        if (
            spec.presets.unknown_headers_as_custom
            and _normalise_header(header) not in spec.presets.ignored_headers
        ):
            custom[header] = header.strip()[:100]
    return mapping, custom


def _resolve_extra_tags(headers: list[str], spec: ImportSourceSpec) -> list[str]:
    """Additional tag columns for a preset (Jira issue type, components)."""
    by_normalised = {_normalise_header(header): header for header in headers}
    resolved: list[str] = []
    for alias in spec.presets.extra_tag_aliases:
        header = by_normalised.get(_normalise_header(alias))
        if header is not None and header not in resolved:
            resolved.append(header)
    return resolved


def _resolve_mapping(
    headers: list[str],
    spec: ImportSourceSpec,
    raw_map: str | None,
) -> tuple[dict[str, str], dict[str, str]]:
    auto, auto_custom = _auto_mapping(headers, spec)
    explicit, explicit_custom = _parse_column_map(raw_map)
    by_exact = {header: header for header in headers}
    by_normalised = {_normalise_header(header): header for header in headers}

    def resolve(header: str, target: str) -> str:
        found = by_exact.get(header) or by_normalised.get(_normalise_header(header))
        if found is None:
            raise _invalid(
                f"column_map target {target!r} names {header!r}, which is not a column "
                "in this file.",
                "Use one of: " + ", ".join(headers) + ".",
            )
        return found

    mapping = dict(auto)
    for target, header in explicit.items():
        mapping[target] = resolve(header, target)
    custom = dict(auto_custom)
    for header, field_name in explicit_custom.items():
        custom[resolve(header, "custom_fields")] = field_name
    return mapping, custom


def _cell(row: dict[str, str], header: str | None) -> str:
    if header is None:
        return ""
    value = row.get(header)
    return "" if value is None else str(value)


def _translate_table(
    *,
    source: str,
    rows: list[dict[str, str]],
    mapping: dict[str, str],
    custom: dict[str, str],
    extra_tags: list[str],
    caller: User,
    project_name: str,
    prefix: str,
    description: str | None,
) -> SourceParseResult:
    builder = _ArchiveBuilder(
        caller, project_name=project_name, prefix=prefix, description=description
    )

    def get(target: str) -> str | None:
        return mapping.get(target)

    if get("title") is None:
        raise _invalid(
            "No title column was found.",
            "Map a column to 'title' (column_map) or rename one to Title/Name/Summary.",
        )
    status_header = get("status")
    section_header = get("section")
    completed_header = get("completed_at")

    for index, row in enumerate(rows, start=2):
        title = _cell(row, get("title")).strip()
        if not title:
            builder.fail(
                "row_missing_title",
                "The title column is empty; the row was skipped.",
                index,
            )
            continue
        status_name = _cell(row, status_header).strip()
        completed = _cell(row, completed_header).strip()
        if not status_name and not completed:
            status_name = "Todo"
        completed_at: datetime | None = None
        if completed and _truthy(completed):
            status_name = "Done"
            completed_at = parse_datetime(
                completed, row=index, field_name="completed", builder=builder
            )
        status = builder.status(status_name)
        section = _cell(row, section_header).strip()
        board = builder.board(section) if section else None

        assignee_email = _cell(row, get("assignee_email")).strip() or None
        assignee_name = (
            _cell(row, get("assignee_username")).strip() or _cell(row, get("assignee")).strip()
        )
        assignee_id = (
            builder.assignee(assignee_name, assignee_email)
            if (assignee_name or assignee_email)
            else None
        )
        creator_name = _cell(row, get("creator")).strip()
        creator_id = builder._add_user(creator_name) if creator_name else None

        tags: list[TagRead] = []
        tag_values = [_cell(row, get("tags")), *(_cell(row, header) for header in extra_tags)]
        for name in (part for value in tag_values for part in _split_tags(value)):
            tag = builder.tag(name)
            if tag is not None and tag not in tags:
                tags.append(tag)

        custom_fields: dict[str, object] = {}
        for header, field_name in custom.items():
            value = _cell(row, header).strip()
            if value:
                custom_fields[field_name] = value

        entry = builder.task(
            row=index,
            title=title,
            status=status,
            board=board,
            description=_cell(row, get("description")),
            priority=parse_priority(_cell(row, get("priority")), row=index, builder=builder),
            assignee_id=assignee_id,
            creator_id=creator_id,
            due_date=parse_date(
                _cell(row, get("due_date")), row=index, field_name="due date", builder=builder
            ),
            start_date=parse_date(
                _cell(row, get("start_date")), row=index, field_name="start date", builder=builder
            ),
            estimate=parse_estimate(_cell(row, get("estimate")), row=index, builder=builder),
            tags=tags,
            custom_fields=custom_fields,
            created_at=parse_datetime(
                _cell(row, get("created_at")), row=index, field_name="created", builder=builder
            ),
            updated_at=parse_datetime(
                _cell(row, get("updated_at")), row=index, field_name="updated", builder=builder
            ),
            completed_at=completed_at,
            source_key=_cell(row, get("task_key")).strip() or None,
            parent_key=_cell(row, get("parent_key")).strip() or None,
        )
        comment_text = _cell(row, get("comment"))
        if comment_text.strip():
            builder.comment(entry, author_id=creator_id, body=comment_text)

    if not rows:
        builder.fail("empty_source", "The file has a header but no data rows.")
    result = builder.build()
    result.source = source
    result.mapping = {
        **mapping,
        **{f"tags.{header}": header for header in extra_tags},
        **{f"custom_fields.{name}": header for header, name in custom.items()},
    }
    return result


# ---------------------------------------------------------------------------
# Trello JSON
# ---------------------------------------------------------------------------


def _translate_trello(
    payload: dict[str, Any],
    *,
    caller: User,
    project_name: str,
    prefix: str,
    source: str,
) -> SourceParseResult:
    builder = _ArchiveBuilder(caller, project_name=project_name, prefix=prefix, description=None)
    members = {
        str(member.get("id")): (
            str(member.get("username") or member.get("fullName") or member.get("id")),
            member.get("fullName"),
        )
        for member in payload.get("members") or []
        if isinstance(member, dict)
    }

    def member_id(raw: Any) -> int | None:
        if raw is None:
            return None
        username, display = members.get(str(raw), (str(raw), None))
        return builder._add_user(username, display_name=display)

    lists = {
        str(item.get("id")): str(item.get("name") or "List")
        for item in payload.get("lists") or []
        if isinstance(item, dict)
    }
    labels: dict[str, TagRead | None] = {}
    for label in payload.get("labels") or []:
        if not isinstance(label, dict):
            continue
        name = str(label.get("name") or label.get("color") or "label")
        labels[str(label.get("id"))] = builder.tag(name)

    custom_names = {
        str(item.get("id")): str(item.get("name") or item.get("id"))
        for item in payload.get("customFields") or []
        if isinstance(item, dict)
    }

    create_dates: dict[str, datetime] = {}
    comment_rows: dict[str, list[tuple[str, int | None, datetime | None]]] = {}
    for action in payload.get("actions") or []:
        if not isinstance(action, dict):
            continue
        data = action.get("data")
        if not isinstance(data, dict):
            continue
        card = data.get("card")
        card_id = str(card.get("id")) if isinstance(card, dict) else ""
        when = _try_datetime(str(action.get("date") or ""))
        if action.get("type") == "createCard" and card_id and when is not None:
            create_dates.setdefault(card_id, when)
        if action.get("type") == "commentCard" and card_id:
            creator = action.get("memberCreator") or {}
            author = member_id(creator.get("id")) if isinstance(creator, dict) else None
            comment_rows.setdefault(card_id, []).append((str(data.get("text") or ""), author, when))

    checklist_items: dict[str, list[str]] = {}
    for checklist in payload.get("checklists") or []:
        if not isinstance(checklist, dict):
            continue
        for item in checklist.get("checkItems") or []:
            if not isinstance(item, dict):
                continue
            checklist_items.setdefault(str(checklist.get("id")), []).append(
                str(item.get("name") or "")
            )

    cards = [card for card in payload.get("cards") or [] if isinstance(card, dict)]
    if not cards:
        builder.fail("empty_source", "The Trello export has no cards.")
    attachment_total = 0
    for index, card in enumerate(cards, start=2):
        if len(builder.tasks) >= MAX_SOURCE_ROWS:
            builder.fail(
                "too_many_rows",
                f"The Trello export has more than {MAX_SOURCE_ROWS} cards; the rest were ignored.",
            )
            break
        title = str(card.get("name") or "").strip()
        if not title:
            builder.fail(
                "row_missing_title",
                "The card has no name; it was skipped.",
                index,
            )
            continue
        list_name = lists.get(str(card.get("idList")), "Todo")
        if card.get("closed") is True:
            list_name = "Done"
        status = builder.status(list_name)
        description_parts = [str(card.get("desc") or "")]
        for checklist_id in card.get("idChecklists") or []:
            items = checklist_items.get(str(checklist_id)) or []
            if items:
                description_parts.append("Checklist:\n" + "\n".join(f"- {item}" for item in items))
        raw_members = [member_id(raw) for raw in card.get("idMembers") or []]
        card_members: list[int] = [member for member in raw_members if member is not None]
        tags: list[TagRead] = []
        for raw in card.get("idLabels") or []:
            tag = labels.get(str(raw))
            if tag is not None and tag not in tags:
                tags.append(tag)
        custom_fields: dict[str, object] = {}
        for item in card.get("customFieldItems") or []:
            if not isinstance(item, dict):
                continue
            field_name = custom_names.get(
                str(item.get("idCustomField")), str(item.get("idCustomField"))
            )
            value = item.get("value") or {}
            if isinstance(value, dict):
                chosen = next(
                    (
                        value[key]
                        for key in ("text", "number", "date", "checked")
                        if value.get(key) not in (None, "")
                    ),
                    None,
                )
                if chosen is not None:
                    custom_fields[field_name] = chosen
        created = create_dates.get(str(card.get("id")))
        updated = _try_datetime(str(card.get("dateLastActivity") or "")) or created
        due = _try_datetime(str(card.get("due") or ""))
        attachments = card.get("attachments") or []
        if isinstance(attachments, list):
            attachment_total += len(attachments)
        entry = builder.task(
            row=index,
            title=title,
            status=status,
            description="\n\n".join(part for part in description_parts if part.strip()),
            assignee_id=card_members[0] if card_members else None,
            watcher_ids=card_members[1:],
            due_date=due.date() if due is not None else None,
            tags=tags,
            custom_fields=custom_fields,
            created_at=created,
            updated_at=updated,
            completed_at=(updated or builder.now) if card.get("closed") is True else None,
            source_key=str(card.get("idShort") or card.get("id") or "") or None,
        )
        for text, author, when in comment_rows.get(str(card.get("id")), []):
            builder.comment(entry, author_id=author, body=text, created_at=when)
    builder.note_attachments(attachment_total)
    result = builder.build()
    result.source = source
    return result


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _invalid(message: str, detail: str) -> Exception:
    from app.errors import AppError

    return AppError(
        "import_invalid",
        message,
        422,
        fields={"file": [detail]},
    )


def _project_name(raw: str | None, file_name: str | None, source: str) -> str:
    if raw is not None and raw.strip():
        return raw.strip()[:150]
    stem = Path(Path(file_name or "").name).stem.strip()
    if stem:
        cleaned = re.sub(r"[_\-.]+", " ", stem).strip()
        if cleaned:
            return cleaned[:150]
    return f"{source.capitalize()} import"


def _prefix_from_name(name: str) -> str:
    cleaned = re.sub(r"[^0-9A-Z]", "", name.upper())[:5]
    if len(cleaned) < 2:
        cleaned = (cleaned + "IMP")[:5]
    return cleaned


def detect_import_source(file_name: str | None, content: bytes) -> str:
    """Best-effort source detection for ``source=auto`` imports."""
    return _detect_source(file_name, content)


def _detect_source(file_name: str | None, content: bytes) -> str:
    for spec in _AUTO_DETECT_ORDER:
        detector = spec.detect
        if detector is not None and detector(file_name, content):
            return spec.id
    return _AUTO_DETECT_ORDER[-1].id


def list_import_source_specs() -> list[ImportSourceSpec]:
    """Registry metadata in UI order (excludes the ``auto`` pseudo-source)."""
    return list(_IMPORT_SOURCE_SPECS)


def get_import_source_spec(source: str) -> ImportSourceSpec | None:
    return IMPORT_SOURCE_REGISTRY.get(source)


def parse_import_source(
    source: str,
    content: bytes,
    *,
    caller: User,
    column_map: str | None = None,
    project_name: str | None = None,
    file_name: str | None = None,
) -> SourceParseResult:
    """Translate one uploaded file into a project archive.

    ``source`` is one of :data:`IMPORT_SOURCES`; ``auto`` detects from the file
    name and content. Row-level issues are returned on the result, not raised;
    an unusable file (empty, unparsable, bad mapping) raises the canonical
    ``import_invalid`` problem.
    """
    chosen = (source or DEFAULT_IMPORT_SOURCE).strip().lower()
    if chosen == "auto":
        chosen = detect_import_source(file_name, content)
    if chosen not in IMPORT_SOURCE_REGISTRY or chosen == "auto":
        raise _invalid(
            f"source {source!r} is not supported.",
            "Use one of: " + ", ".join(spec.id for spec in _IMPORT_SOURCE_SPECS) + ".",
        )
    spec = IMPORT_SOURCE_REGISTRY[chosen]
    if spec.capabilities.is_native_archive or spec.parse is None:
        raise _invalid(
            f"source={spec.id} is parsed by the archive pipeline, not this module.",
            f"Upload a {spec.label}.",
        )
    if content[:4] == b"PK\x03\x04" and not spec.presets.xlsx:
        xlsx_names = [s.id.capitalize() for s in _IMPORT_SOURCE_SPECS if s.presets.xlsx]
        if xlsx_names:
            joined = " or ".join(xlsx_names)
            raise _invalid(
                f"Excel files are only supported for the {joined} source.",
                f"Re-export as CSV or choose the {joined} source.",
            )
        raise _invalid("Excel files are not supported.", "Re-export as CSV.")
    result = spec.parse(
        content,
        caller=caller,
        column_map=column_map,
        project_name=project_name,
        file_name=file_name,
    )
    result.source = spec.id
    return result

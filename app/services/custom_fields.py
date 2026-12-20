"""Custom-field service: library CRUD, project enablement and typed values.

Definitions are workspace-scoped; projects enable them with local settings.
Task values are validated against the definition and stored twice: the
canonical JSON value plus typed projection columns used by filters and sorts.

The pre-existing opaque Task.custom_fields object is preserved: undefined
keys pass through untouched, defined keys are validated against their field,
and typed writes mirror their rendered value back into it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import cast

from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, conflict, not_found, validation_error
from app.models import (
    CustomField,
    Project,
    ProjectCustomField,
    Task,
    TaskCustomFieldValue,
    User,
)
from app.ordering import initial_key, key_between
from app.schemas.common import Items
from app.schemas.custom_fields import (
    CustomFieldCreate,
    CustomFieldOption,
    CustomFieldPatch,
    CustomFieldRead,
    CustomFieldValueInput,
    ProjectCustomFieldCreate,
    ProjectCustomFieldPatch,
    ProjectCustomFieldRead,
    TaskCustomFieldValueRead,
    TaskFieldQuery,
)
from app.services.authz import require_project_role, require_workspace_role
from app.vocabularies import SELECT_FIELD_TYPES, CustomFieldType

#: Longest stored text value (characters).
MAX_TEXT_LENGTH = 2000
#: Most options one select field may define.
MAX_OPTIONS = 100
#: Code default for the per-project field cap; overridable at runtime.
DEFAULT_CUSTOM_FIELD_LIMIT = 100
#: Numbers above this magnitude cannot be represented by the NUMERIC(24, 6)
#: projection column, so they are rejected instead of failing on insert.
MAX_NUMBER = Decimal("1e15")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# --- errors and small helpers -------------------------------------------------


def _invalid(field: str, detail: str, code: str = "invalid_custom_field_value") -> AppError:
    return validation_error(code, "Invalid custom field value.", field, detail)


def _as_type(value: str) -> CustomFieldType:
    return cast(CustomFieldType, value)


def field_options(field: CustomField) -> list[CustomFieldOption]:
    """The definition's options as validated models."""
    return [CustomFieldOption.model_validate(option) for option in field.options or []]


def field_read(field: CustomField) -> CustomFieldRead:
    return CustomFieldRead(
        id=field.id,
        workspace_id=field.workspace_id,
        name=field.name,
        field_type=_as_type(field.field_type),
        description=field.description,
        options=field_options(field),
        is_archived=field.is_archived,
        created_at=field.created_at,
        updated_at=field.updated_at,
    )


def _project_field_read(setting: ProjectCustomField, field: CustomField) -> ProjectCustomFieldRead:
    return ProjectCustomFieldRead(
        project_id=setting.project_id,
        field=field_read(field),
        is_required=setting.is_required,
        default_value=setting.default_value,
        position_key=setting.position_key,
        created_at=setting.created_at,
        updated_at=setting.updated_at,
    )


def _option_of(field: CustomField, raw: str, path: str) -> CustomFieldOption:
    """Resolve an option by id first, then case-insensitive label."""
    options = field_options(field)
    for option in options:
        if option.id == raw:
            return option
    wanted = raw.strip().casefold()
    matches = [option for option in options if option.label.casefold() == wanted]
    if len(matches) == 1:
        return matches[0]
    raise _invalid(
        path,
        f"{raw!r} is not an option of field {field.name!r}.",
        "invalid_custom_field_option",
    )


def _validate_options(field_type: str, options: list[CustomFieldOption]) -> list[dict[str, object]]:
    if field_type in SELECT_FIELD_TYPES:
        if not options:
            raise validation_error(
                "invalid_custom_field_options",
                "Select fields need at least one option.",
                "options",
                "Provide the options users can choose from.",
            )
    elif options:
        raise validation_error(
            "invalid_custom_field_options",
            "Only select fields can define options.",
            "options",
            "Remove the options or use a select field type.",
        )
    if len(options) > MAX_OPTIONS:
        raise validation_error(
            "invalid_custom_field_options",
            "Too many options.",
            "options",
            f"At most {MAX_OPTIONS} options are allowed.",
        )
    ids: set[str] = set()
    labels: set[str] = set()
    for option in options:
        if option.id in ids:
            raise validation_error(
                "invalid_custom_field_options",
                "Option ids must be unique.",
                "options",
                f"Duplicate option id {option.id!r}.",
            )
        if option.label.casefold() in labels:
            raise validation_error(
                "invalid_custom_field_options",
                "Option labels must be unique.",
                "options",
                f"Duplicate option label {option.label!r}.",
            )
        ids.add(option.id)
        labels.add(option.label.casefold())
    return [option.model_dump() for option in options]


# --- typed values -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ParsedValue:
    """A validated value plus its typed projections."""

    field: CustomField
    value_json: object
    text: str | None = None
    number: Decimal | None = None
    value_date: date | None = None
    boolean: bool | None = None
    option_ids: list[str] | None = None


def _is_empty(raw: object) -> bool:
    if raw is None:
        return True
    if isinstance(raw, str):
        return raw.strip() == ""
    if isinstance(raw, list):
        return len(raw) == 0
    return False


def parse_value(field: CustomField, raw: object, path: str) -> ParsedValue | None:
    """Validate *raw* against *field*; None means "clear the value"."""
    if _is_empty(raw):
        return None
    field_type = _as_type(field.field_type)
    if field_type == "text":
        if not isinstance(raw, str):
            raise _invalid(path, "Text fields take a string.")
        text = raw.strip()
        if len(text) > MAX_TEXT_LENGTH:
            raise _invalid(path, f"Text is longer than {MAX_TEXT_LENGTH} characters.")
        return ParsedValue(field=field, value_json=text, text=text)
    if field_type == "number":
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise _invalid(path, "Number fields take a JSON number.")
        if isinstance(raw, float) and not math.isfinite(raw):
            raise _invalid(path, "Number fields take a finite JSON number.")
        number = Decimal(str(raw))
        if abs(number) > MAX_NUMBER:
            raise _invalid(path, "Number is outside the supported range.")
        return ParsedValue(field=field, value_json=raw, number=number)
    if field_type == "date":
        if not isinstance(raw, str) or not _DATE_RE.match(raw.strip()):
            raise _invalid(path, "Date fields take an ISO date (YYYY-MM-DD).")
        try:
            parsed = date.fromisoformat(raw.strip())
        except ValueError:
            raise _invalid(path, "Date fields take a valid ISO date (YYYY-MM-DD).") from None
        return ParsedValue(field=field, value_json=parsed.isoformat(), value_date=parsed)
    if field_type == "single_select":
        if not isinstance(raw, str):
            raise _invalid(path, "Single-select fields take one option id or label.")
        option = _option_of(field, raw, path)
        return ParsedValue(field=field, value_json=option.id, text=option.id)
    if field_type == "multi_select":
        if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
            raise _invalid(path, "Multi-select fields take a list of option ids or labels.")
        option_ids: list[str] = []
        for item in raw:
            option_id = _option_of(field, item, path).id
            if option_id not in option_ids:
                option_ids.append(option_id)
        if not option_ids:
            return None
        return ParsedValue(field=field, value_json=option_ids, option_ids=option_ids)
    if field_type == "checkbox":
        if not isinstance(raw, bool):
            raise _invalid(path, "Checkbox fields take true or false.")
        return ParsedValue(field=field, value_json=raw, boolean=raw)
    raise _invalid(path, "Unsupported custom field type.")  # pragma: no cover


def render_legacy(field: CustomField, value: object) -> object:
    """Human-readable value for the legacy custom_fields mirror."""
    field_type = _as_type(field.field_type)
    if field_type == "single_select":
        for option in field_options(field):
            if option.id == value:
                return option.label
        return value
    if field_type == "multi_select" and isinstance(value, list):
        labels = {option.id: option.label for option in field_options(field)}
        return [labels.get(str(item), str(item)) for item in value]
    return value


# --- enabled fields -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EnabledField:
    setting: ProjectCustomField
    field: CustomField


async def enabled_fields(db: AsyncSession, project_id: int) -> list[EnabledField]:
    """A project's enabled fields in display order."""
    rows = await db.execute(
        select(ProjectCustomField, CustomField)
        .join(CustomField, CustomField.id == ProjectCustomField.field_id)
        .where(ProjectCustomField.project_id == project_id)
        .order_by(ProjectCustomField.position_key, CustomField.id)
    )
    return [EnabledField(setting=setting, field=field) for setting, field in rows.all()]


async def task_value_rows(db: AsyncSession, task_id: int) -> dict[int, TaskCustomFieldValue]:
    """A task's typed value rows keyed by field id."""
    rows = await db.scalars(
        select(TaskCustomFieldValue).where(TaskCustomFieldValue.task_id == task_id)
    )
    return {row.field_id: row for row in rows.all()}


async def task_values_map(
    db: AsyncSession, task_ids: list[int]
) -> dict[int, list[TaskCustomFieldValueRead]]:
    """Typed values per task in one query (empty lists are omitted)."""
    if not task_ids:
        return {}
    rows = await db.scalars(
        select(TaskCustomFieldValue)
        .where(TaskCustomFieldValue.task_id.in_(task_ids))
        .order_by(TaskCustomFieldValue.task_id, TaskCustomFieldValue.field_id)
    )
    grouped: dict[int, list[TaskCustomFieldValueRead]] = {}
    for row in rows.all():
        grouped.setdefault(row.task_id, []).append(
            TaskCustomFieldValueRead(field_id=row.field_id, value=row.value_json)
        )
    return grouped


# --- task value plans ---------------------------------------------------------


@dataclass(slots=True)
class TaskFieldPlan:
    """Validated task-field writes ready to apply after the task row exists.

    legacy_provided distinguishes "leave the legacy object alone" from an
    explicit null that clears it, which matters because the object is still a
    full-replacement input on the old API surface.
    """

    legacy: dict[str, object] | None
    legacy_provided: bool
    upserts: list[ParsedValue]
    clears: list[int]


async def plan_task_fields(
    db: AsyncSession,
    project: Project,
    *,
    legacy: dict[str, object] | None = None,
    legacy_provided: bool = False,
    typed: list[CustomFieldValueInput] | None = None,
    current_legacy: dict[str, object] | None = None,
    existing: dict[int, TaskCustomFieldValue] | None = None,
    is_create: bool = False,
) -> TaskFieldPlan:
    """Validate legacy/typed inputs (and create defaults) into one plan.

    Raises the canonical 422 problem for unknown, disabled or ill-typed
    fields, required fields left empty on create/clear, and duplicate ids.
    """
    if not legacy_provided and typed is None and not is_create:
        return TaskFieldPlan(legacy=None, legacy_provided=False, upserts=[], clears=[])

    enabled = await enabled_fields(db, project.id)
    by_id = {entry.field.id: entry for entry in enabled}
    by_name = {entry.field.name: entry for entry in enabled}
    existing_rows = existing or {}
    provided: dict[int, ParsedValue | None] = {}

    def check_required(field: CustomField, value: ParsedValue | None) -> None:
        entry = by_id[field.id]
        if entry.setting.is_required and value is None:
            raise _invalid(
                f"custom_field_values.{field.id}",
                f"Field {field.name!r} is required.",
                "required_custom_field",
            )

    if legacy_provided:
        for name, raw in (legacy or {}).items():
            entry = by_name.get(name)
            if entry is None:
                continue
            parsed = parse_value(entry.field, raw, f"custom_fields.{name}")
            check_required(entry.field, parsed)
            provided[entry.field.id] = parsed

    if typed is not None:
        for item in typed:
            if item.field_id in provided:
                raise _invalid(
                    f"custom_field_values.{item.field_id}",
                    "A field value is supplied more than once.",
                    "duplicate_custom_field_value",
                )
            entry = by_id.get(item.field_id)
            if entry is None:
                raise _invalid(
                    f"custom_field_values.{item.field_id}",
                    "That field is not enabled in this project.",
                    "unknown_custom_field",
                )
            parsed = parse_value(entry.field, item.value, f"custom_field_values.{item.field_id}")
            check_required(entry.field, parsed)
            provided[item.field_id] = parsed

    if is_create:
        for entry in enabled:
            if entry.field.id in provided:
                continue
            if entry.setting.default_value is None:
                continue
            parsed = parse_value(
                entry.field,
                entry.setting.default_value,
                f"custom_field_values.{entry.field.id}",
            )
            if parsed is not None:
                provided[entry.field.id] = parsed
        for entry in enabled:
            if not entry.setting.is_required:
                continue
            if entry.field.id not in provided or provided[entry.field.id] is None:
                raise _invalid(
                    f"custom_field_values.{entry.field.id}",
                    f"Field {entry.field.name!r} is required.",
                    "required_custom_field",
                )

    merged: dict[str, object] | None
    if legacy_provided:
        merged = dict(legacy) if legacy is not None else None
    elif typed is not None:
        merged = dict(current_legacy or {})
    else:
        merged = None

    upserts: list[ParsedValue] = []
    clears: list[int] = []
    mirror: dict[str, object] = {}
    for field_id, parsed in provided.items():
        field = by_id[field_id].field
        if parsed is None:
            if field_id in existing_rows:
                clears.append(field_id)
            if merged is not None:
                merged.pop(field.name, None)
            continue
        upserts.append(parsed)
        mirror[field.name] = render_legacy(field, parsed.value_json)
    if merged is None and mirror:
        merged = dict(mirror)
    elif merged is not None:
        merged.update(mirror)

    return TaskFieldPlan(
        legacy=merged,
        legacy_provided=legacy_provided or typed is not None,
        upserts=upserts,
        clears=clears,
    )


async def apply_task_field_plan(
    db: AsyncSession,
    task: Task,
    plan: TaskFieldPlan,
    existing: dict[int, TaskCustomFieldValue] | None = None,
) -> bool:
    """Write a plan onto *task*; returns whether anything effectively changed."""
    rows = existing if existing is not None else await task_value_rows(db, task.id)
    changed = False
    for parsed in plan.upserts:
        row = rows.get(parsed.field.id)
        if row is None:
            row = TaskCustomFieldValue(task_id=task.id, field_id=parsed.field.id)
            db.add(row)
            rows[parsed.field.id] = row
        if row.value_json != parsed.value_json:
            changed = True
        row.value_json = parsed.value_json
        row.value_text = parsed.text
        row.value_number = parsed.number
        row.value_date = parsed.value_date
        row.value_bool = parsed.boolean
        row.option_ids = parsed.option_ids
    for field_id in plan.clears:
        row = rows.pop(field_id, None)
        if row is not None:
            await db.delete(row)
            changed = True
    if plan.legacy_provided and plan.legacy != task.custom_fields:
        task.custom_fields = plan.legacy
        changed = True
    return changed


async def copy_task_values(db: AsyncSession, source: Task, target: Task) -> None:
    """Copy typed values to a duplicated task (same project, same fields)."""
    rows = await db.scalars(
        select(TaskCustomFieldValue).where(TaskCustomFieldValue.task_id == source.id)
    )
    for row in rows.all():
        db.add(
            TaskCustomFieldValue(
                task_id=target.id,
                field_id=row.field_id,
                value_json=row.value_json,
                value_text=row.value_text,
                value_number=row.value_number,
                value_date=row.value_date,
                value_bool=row.value_bool,
                option_ids=list(row.option_ids) if row.option_ids is not None else None,
            )
        )


# --- workspace library CRUD ---------------------------------------------------


async def _name_taken(
    db: AsyncSession, workspace_id: int, name: str, *, exclude_id: int | None = None
) -> bool:
    stmt = select(CustomField.id).where(
        CustomField.workspace_id == workspace_id,
        func.lower(CustomField.name) == name.strip().lower(),
    )
    if exclude_id is not None:
        stmt = stmt.where(CustomField.id != exclude_id)
    return await db.scalar(stmt.limit(1)) is not None


async def _workspace_field(db: AsyncSession, workspace_id: int, field_id: int) -> CustomField:
    field = await db.get(CustomField, field_id)
    if field is None or field.workspace_id != workspace_id:
        raise not_found("Custom field")
    return field


async def list_workspace_fields(
    db: AsyncSession, user: User, workspace_id: int, *, include_archived: bool = False
) -> Items[CustomFieldRead]:
    """List the workspace field library (workspace viewer+)."""
    await require_workspace_role(db, user, workspace_id, "viewer")
    stmt = select(CustomField).where(CustomField.workspace_id == workspace_id)
    if not include_archived:
        stmt = stmt.where(CustomField.is_archived.is_(False))
    fields = (await db.scalars(stmt.order_by(CustomField.name, CustomField.id))).all()
    return Items(items=[field_read(field) for field in fields])


async def get_workspace_field(
    db: AsyncSession, user: User, workspace_id: int, field_id: int
) -> CustomFieldRead:
    """Read one library definition (workspace viewer+)."""
    await require_workspace_role(db, user, workspace_id, "viewer")
    return field_read(await _workspace_field(db, workspace_id, field_id))


async def create_workspace_field(
    db: AsyncSession, user: User, workspace_id: int, payload: CustomFieldCreate
) -> CustomFieldRead:
    """Create a library definition (workspace admin+)."""
    await require_workspace_role(db, user, workspace_id, "admin")
    if await _name_taken(db, workspace_id, payload.name):
        raise conflict("field_name_taken", "A custom field with that name already exists.")
    options = _validate_options(payload.field_type, payload.options)
    field = CustomField(
        workspace_id=workspace_id,
        name=payload.name,
        field_type=payload.field_type,
        description=payload.description,
        options=options,
    )
    db.add(field)
    await db.commit()
    return field_read(field)


async def update_workspace_field(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    field_id: int,
    payload: CustomFieldPatch,
) -> CustomFieldRead:
    """Rename/edit a definition (workspace admin+); the type never changes."""
    await require_workspace_role(db, user, workspace_id, "admin")
    field = await _workspace_field(db, workspace_id, field_id)
    data = payload.model_dump(exclude_unset=True)
    if "name" in data:
        if data["name"] is None:
            raise validation_error(
                "validation_error", "Request validation failed.", "name", "Input should be a string"
            )
        name = str(data["name"])
        if await _name_taken(db, workspace_id, name, exclude_id=field.id):
            raise conflict("field_name_taken", "A custom field with that name already exists.")
        field.name = name
    if "description" in data:
        field.description = cast(str | None, data["description"])
    if "is_archived" in data and data["is_archived"] is not None:
        field.is_archived = bool(data["is_archived"])
    if "options" in data and data["options"] is not None:
        options = [CustomFieldOption.model_validate(option) for option in data["options"]]
        validated = _validate_options(field.field_type, options)
        old_ids = {option.id for option in field_options(field)}
        removed = old_ids - {option.id for option in options}
        if removed:
            used_by_task = await db.scalar(
                select(TaskCustomFieldValue.task_id)
                .where(
                    TaskCustomFieldValue.field_id == field.id,
                    or_(
                        TaskCustomFieldValue.value_text.in_(removed),
                        TaskCustomFieldValue.option_ids.overlap(sorted(removed)),
                    ),
                )
                .limit(1)
            )
            settings = (
                await db.scalars(
                    select(ProjectCustomField).where(ProjectCustomField.field_id == field.id)
                )
            ).all()
            used_by_default = any(
                setting.default_value is not None
                and removed
                & {
                    str(item)
                    for item in (
                        setting.default_value
                        if isinstance(setting.default_value, list)
                        else [setting.default_value]
                    )
                }
                for setting in settings
            )
            if used_by_task is not None or used_by_default:
                raise conflict(
                    "option_in_use",
                    "An option still used by task values or a project default cannot be "
                    "removed; relabel it instead.",
                )
        field.options = validated
    await db.commit()
    return field_read(field)


async def delete_workspace_field(
    db: AsyncSession, user: User, workspace_id: int, field_id: int
) -> None:
    """Delete a definition (workspace admin+); 409 while any project uses it."""
    await require_workspace_role(db, user, workspace_id, "admin")
    field = await _workspace_field(db, workspace_id, field_id)
    if (
        await db.scalar(
            select(ProjectCustomField.project_id)
            .where(ProjectCustomField.field_id == field.id)
            .limit(1)
        )
        is not None
    ):
        raise conflict(
            "field_in_use",
            "This field is enabled in a project; disable it there first.",
        )
    await db.delete(field)
    await db.commit()
    return None


# --- project enablement -------------------------------------------------------


async def list_project_fields(
    db: AsyncSession, user: User, project_id: int
) -> Items[ProjectCustomFieldRead]:
    """List a project's enabled fields in display order (project viewer+)."""
    project, _ = await require_project_role(db, user, project_id, "viewer")
    rows = await db.execute(
        select(ProjectCustomField, CustomField)
        .join(CustomField, CustomField.id == ProjectCustomField.field_id)
        .where(ProjectCustomField.project_id == project.id)
        .order_by(ProjectCustomField.position_key, CustomField.id)
    )
    return Items(items=[_project_field_read(setting, field) for setting, field in rows.all()])


async def enable_project_field(
    db: AsyncSession,
    user: User,
    project_id: int,
    payload: ProjectCustomFieldCreate,
    *,
    limit: int = DEFAULT_CUSTOM_FIELD_LIMIT,
) -> ProjectCustomFieldRead:
    """Enable a workspace field on a project (project admin+)."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    field = await db.get(CustomField, payload.field_id)
    if field is None or field.workspace_id != project.workspace_id:
        raise not_found("Custom field")
    if field.is_archived:
        raise validation_error(
            "field_archived",
            "That custom field is archived.",
            "field_id",
            "Unarchive it in the workspace library first.",
        )
    existing = await db.get(ProjectCustomField, (project.id, field.id))
    if existing is not None:
        raise conflict("field_already_enabled", "That field is already enabled in this project.")
    count = await db.scalar(
        select(func.count())
        .select_from(ProjectCustomField)
        .where(ProjectCustomField.project_id == project.id)
    )
    if count is not None and int(count) >= limit:
        raise conflict(
            "custom_field_limit",
            f"This project already has {limit} custom fields enabled.",
        )
    default_value: object | None = None
    if payload.default_value is not None:
        parsed = parse_value(field, payload.default_value, "default_value")
        default_value = parsed.value_json if parsed is not None else None
    last_key = await db.scalar(
        select(ProjectCustomField.position_key)
        .where(ProjectCustomField.project_id == project.id)
        .order_by(ProjectCustomField.position_key.desc())
        .limit(1)
    )
    position_key = initial_key() if last_key is None else key_between(last_key, None)
    setting = ProjectCustomField(
        project_id=project.id,
        field_id=field.id,
        is_required=payload.is_required,
        default_value=default_value,
        position_key=position_key,
    )
    db.add(setting)
    await db.commit()
    return _project_field_read(setting, field)


async def update_project_field(
    db: AsyncSession,
    user: User,
    project_id: int,
    field_id: int,
    payload: ProjectCustomFieldPatch,
) -> ProjectCustomFieldRead:
    """Update a project's field settings (project admin+)."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    setting = await db.get(ProjectCustomField, (project.id, field_id))
    if setting is None:
        raise not_found("Project custom field")
    field = await db.get(CustomField, field_id)
    assert field is not None  # FK guarantees the definition exists
    data = payload.model_dump(exclude_unset=True)
    if "is_required" in data and data["is_required"] is not None:
        setting.is_required = bool(data["is_required"])
    if "default_value" in data:
        raw = data["default_value"]
        if raw is None:
            setting.default_value = None
        else:
            parsed = parse_value(field, raw, "default_value")
            setting.default_value = parsed.value_json if parsed is not None else None
    await db.commit()
    return _project_field_read(setting, field)


async def disable_project_field(
    db: AsyncSession, user: User, project_id: int, field_id: int
) -> None:
    """Disable a field on a project (project admin+); 409 while values exist."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    setting = await db.get(ProjectCustomField, (project.id, field_id))
    if setting is None:
        raise not_found("Project custom field")
    if (
        await db.scalar(
            select(TaskCustomFieldValue.task_id)
            .where(TaskCustomFieldValue.field_id == field_id)
            .limit(1)
        )
        is not None
    ):
        raise conflict(
            "field_in_use",
            "Tasks still carry values for this field; clear them before disabling it.",
        )
    await db.delete(setting)
    await db.commit()
    return None


# --- list filters and sort ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class FieldSort:
    field_id: int
    column: str
    descending: bool


def _filter_condition(field: CustomField, raw: str, path: str) -> ColumnElement[bool]:
    field_type = _as_type(field.field_type)
    if field_type == "text":
        if raw.startswith("~"):
            escaped = raw[1:].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            return TaskCustomFieldValue.value_text.ilike(f"%{escaped}%", escape="\\")
        return TaskCustomFieldValue.value_text == raw
    if field_type == "number":
        try:
            number = Decimal(raw.strip())
        except InvalidOperation:
            raise _invalid(path, "Filter value must be a number.") from None
        return TaskCustomFieldValue.value_number == number
    if field_type == "date":
        try:
            parsed = date.fromisoformat(raw.strip())
        except ValueError:
            raise _invalid(path, "Filter value must be an ISO date (YYYY-MM-DD).") from None
        return TaskCustomFieldValue.value_date == parsed
    if field_type == "checkbox":
        lowered = raw.strip().lower()
        if lowered not in {"true", "false", "1", "0"}:
            raise _invalid(path, "Filter value must be true or false.")
        return TaskCustomFieldValue.value_bool == (lowered in {"true", "1"})
    if field_type == "single_select":
        return TaskCustomFieldValue.value_text == _option_of(field, raw, path).id
    if field_type == "multi_select":
        option_id = _option_of(field, raw, path).id
        return TaskCustomFieldValue.option_ids.contains([option_id])
    raise _invalid(path, "Unsupported custom field type.")  # pragma: no cover


async def resolve_task_field_query(
    db: AsyncSession,
    project_id: int,
    *,
    field_ids: list[int] | None = None,
    values: list[str] | None = None,
    empty_ids: list[int] | None = None,
    sort: str | None = None,
) -> tuple[list[ColumnElement[bool]], FieldSort | None]:
    """Validate list-query field params into SQL conditions and a sort spec."""
    field_ids = field_ids or []
    values = values or []
    empty_ids = empty_ids or []
    if not field_ids and not values and not empty_ids and sort is None:
        return [], None
    enabled = {entry.field.id: entry.field for entry in await enabled_fields(db, project_id)}
    if len(field_ids) != len(values):
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "custom_field_value",
            "Supply one custom_field_value per custom_field_id, in the same order.",
        )
    conditions: list[ColumnElement[bool]] = []
    for field_id, raw in zip(field_ids, values, strict=True):
        field = enabled.get(field_id)
        if field is None:
            raise _invalid(
                "custom_field_id",
                f"Field {field_id} is not enabled in this project.",
                "unknown_custom_field",
            )
        condition = _filter_condition(field, raw, f"custom_field_value.{field_id}")
        conditions.append(
            exists(
                select(1).where(
                    TaskCustomFieldValue.task_id == Task.id,
                    TaskCustomFieldValue.field_id == field_id,
                    condition,
                )
            )
        )
    for field_id in empty_ids:
        if field_id not in enabled:
            raise _invalid(
                "custom_field_empty",
                f"Field {field_id} is not enabled in this project.",
                "unknown_custom_field",
            )
        conditions.append(
            ~exists(
                select(1).where(
                    TaskCustomFieldValue.task_id == Task.id,
                    TaskCustomFieldValue.field_id == field_id,
                )
            )
        )
    sort_spec: FieldSort | None = None
    if sort is not None:
        field_part, _, direction = sort.partition(":")
        try:
            sort_field_id = int(field_part)
        except ValueError:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "custom_sort",
                "Use '<field_id>:asc' or '<field_id>:desc'.",
            ) from None
        field = enabled.get(sort_field_id)
        if field is None:
            raise _invalid(
                "custom_sort",
                f"Field {sort_field_id} is not enabled in this project.",
                "unknown_custom_field",
            )
        if direction not in {"asc", "desc"}:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "custom_sort",
                "Use '<field_id>:asc' or '<field_id>:desc'.",
            )
        columns = {
            "text": "value_text",
            "number": "value_number",
            "date": "value_date",
            "checkbox": "value_bool",
            "single_select": "value_text",
            "multi_select": "option_ids",
        }
        sort_spec = FieldSort(
            field_id=sort_field_id,
            column=columns[field.field_type],
            descending=direction == "desc",
        )
    return conditions, sort_spec

"""Saved views service: stored filters plus layout, sort, grouping, columns.

A saved view is a named criteria dict (the shape the list endpoints accept)
plus presentation state and sharing. There is deliberately no execution
endpoint: clients replay criteria against the existing list endpoints and
apply ``layout``/``sort``/``group_by``/``visible_columns`` themselves.
Criteria and view fields are validated server-side on every write (unknown
keys or wrong types are a 422) and normalised before storage.

Sharing: a private view is owned by one user and invisible to everyone else
(404, like any project-private resource). A project-shared view is readable
by every member of its project; only its owner or a project admin+ may edit
or delete it (visible-but-insufficient is 403). Default views are a per-user
overlay (``saved_view_default``), so a shared view can be one user's default
without touching its owner's row.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import conflict, forbidden, not_found, validation_error
from app.models import TASK_CATEGORIES, SavedFilter, SavedViewDefault, User
from app.schemas.common import Items
from app.schemas.saved_filters import (
    SavedFilterCreate,
    SavedFilterPatch,
    SavedFilterRead,
    saved_filter_read,
)
from app.services.authz import (
    get_accessible_project,
    has_role,
    visible_project_id_select,
)
from app.services.task_queries import normalize_sort
from app.vocabularies import (
    APPROVAL_STATES,
    DUE_FILTERS,
    TASK_GROUP_FIELDS,
    TASK_PRIORITIES,
)

_CATEGORY_VALUES = TASK_CATEGORIES
_CRITERIA_KEYS = frozenset(
    {
        "status_ids",
        "status_category",
        "assignee_id",
        "project_ids",
        "tag_ids",
        "due",
        "q",
        # EAB-87 list-parity filters.
        "priority",
        "due_before",
        "due_after",
        "start_before",
        "start_after",
        "created_by",
        "watcher",
        "completed",
        # EAB94 milestone filter.
        "is_milestone",
        # EAB103 approval filters.
        "approval_state",
        "approver_id",
        # EAB82 custom-field filters.
        "custom_field_id",
        "custom_field_value",
        "custom_field_empty",
        "custom_sort",
    }
)
_DATE_KEYS = frozenset({"due_before", "due_after", "start_before", "start_after"})
_USER_FILTER_KEYS = frozenset({"assignee_id", "created_by", "watcher", "approver_id"})
_CUSTOM_SORT = re.compile(r"^[1-9]\d*:(asc|desc)$")
_GROUP_BY = re.compile(r"^field:[1-9]\d*$")
#: Keep in sync with web/src/features/saved-views.ts BASE_LIST_COLUMNS:
#: every column the list can render is savable, in both directions.
_COLUMN = re.compile(
    r"^(key|title|status|flags|priority|assignee|due_date|start_date|created_at|updated_at"
    r"|estimate|field:[1-9]\d*)$"
)
#: Most columns one view may pin.
MAX_VISIBLE_COLUMNS = 50
#: Longest stored sort/group expression (matches the column widths).
MAX_EXPRESSION_LENGTH = 120


def _invalid(detail: str) -> Exception:
    return validation_error(
        "validation_error",
        "Request validation failed.",
        "criteria",
        detail,
    )


def _invalid_field(field: str, detail: str) -> Exception:
    return validation_error("validation_error", "Request validation failed.", field, detail)


def _int_list(value: Any, field: str) -> list[int]:
    if not isinstance(value, list) or any(type(item) is not int for item in value):
        raise _invalid(f"{field} must be a list of integer ids.")
    return list(value)


def _id_or_me(value: Any, field: str) -> int | str:
    if value == "me":
        return "me"
    if type(value) is int:
        return value
    raise _invalid(f'{field} must be an integer id or "me".')


def _iso_date(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise _invalid(f"{field} must be an ISO date (YYYY-MM-DD).")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise _invalid(f"{field} must be an ISO date (YYYY-MM-DD).") from None


def validate_criteria(raw: Any) -> dict[str, object]:
    """Validate and normalise a criteria payload (422 on any violation)."""
    if not isinstance(raw, dict):
        raise _invalid("Criteria must be an object.")
    unknown = sorted(set(raw) - _CRITERIA_KEYS)
    if unknown:
        raise _invalid(f"Unknown criteria key(s): {', '.join(unknown)}.")
    normalized: dict[str, object] = {}
    for key, value in raw.items():
        if value is None:
            continue
        if key in ("status_ids", "project_ids", "tag_ids"):
            normalized[key] = _int_list(value, key)
        elif key == "priority":
            if not isinstance(value, list) or any(
                not isinstance(item, str) or item not in TASK_PRIORITIES for item in value
            ):
                raise _invalid("priority must be a list of none, low, medium, high, urgent.")
            normalized[key] = list(value)
        elif key == "approval_state":
            if not isinstance(value, list) or any(
                not isinstance(item, str) or item not in APPROVAL_STATES for item in value
            ):
                raise _invalid(
                    "approval_state must be a list of " + ", ".join(APPROVAL_STATES) + "."
                )
            normalized[key] = list(value)
        elif key in _DATE_KEYS:
            normalized[key] = _iso_date(value, key)
        elif key in ("completed", "is_milestone"):
            if type(value) is not bool:
                raise _invalid(f"{key} must be a boolean.")
            normalized[key] = value
        elif key == "status_category":
            if value not in _CATEGORY_VALUES:
                raise _invalid("status_category must be one of todo, in_progress, done.")
            normalized[key] = value
        elif key in _USER_FILTER_KEYS:
            normalized[key] = _id_or_me(value, key)
        elif key == "due":
            if value not in DUE_FILTERS:
                raise _invalid("due must be one of overdue, today, week, none.")
            normalized[key] = value
        elif key == "q":
            if not isinstance(value, str):
                raise _invalid("q must be a string.")
            normalized[key] = value
        elif key in ("custom_field_id", "custom_field_empty"):
            normalized[key] = _int_list(value, key)
        elif key == "custom_field_value":
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise _invalid("custom_field_value must be a list of strings.")
            normalized[key] = list(value)
        elif key == "custom_sort":
            if not isinstance(value, str) or _CUSTOM_SORT.fullmatch(value) is None:
                raise _invalid('custom_sort must be "<field_id>:asc" or "<field_id>:desc".')
            normalized[key] = value
    pairs = normalized.get("custom_field_id")
    values = normalized.get("custom_field_value")
    if (pairs is None) != (values is None):
        raise _invalid("custom_field_id and custom_field_value must be sent together.")
    if isinstance(pairs, list) and isinstance(values, list) and len(pairs) != len(values):
        raise _invalid("custom_field_id and custom_field_value must have the same length.")
    return normalized


def validate_sort(raw: str | None) -> str | None:
    """Validate the view sort (``field:dir`` or ``field:<id>:dir``)."""
    if raw is None:
        return None
    if len(raw) > MAX_EXPRESSION_LENGTH:
        raise _invalid_field("sort", "Sort expression is too long.")
    if raw.startswith("field:"):
        rest = raw[len("field:") :]
        if _CUSTOM_SORT.fullmatch(rest) is None:
            raise _invalid_field("sort", 'Use "field:<id>:asc" or "field:<id>:desc".')
        return f"field:{rest}"
    return normalize_sort(raw)


def validate_group_by(raw: str | None) -> str | None:
    """Validate the grouping key (a built-in field or ``field:<id>``)."""
    if raw is None:
        return None
    if len(raw) > MAX_EXPRESSION_LENGTH:
        raise _invalid_field("group_by", "Grouping expression is too long.")
    if raw in TASK_GROUP_FIELDS or _GROUP_BY.fullmatch(raw):
        return raw
    raise _invalid_field(
        "group_by",
        "Use one of " + ", ".join(TASK_GROUP_FIELDS) + " or field:<id>.",
    )


def validate_visible_columns(raw: list[str] | None) -> list[str]:
    """Dedupe and validate the list column allowlist (empty = defaults)."""
    if raw is None:
        return []
    if len(raw) > MAX_VISIBLE_COLUMNS:
        raise _invalid_field("visible_columns", f"At most {MAX_VISIBLE_COLUMNS} columns.")
    seen: set[str] = set()
    columns: list[str] = []
    for column in raw:
        if _COLUMN.fullmatch(column) is None:
            raise _invalid_field("visible_columns", f"Unknown column {column!r}.")
        if column not in seen:
            seen.add(column)
            columns.append(column)
    return columns


def _check_sharing(sharing: str, project_id: int | None) -> None:
    if sharing == "project" and project_id is None:
        raise _invalid_field("sharing", "A project-shared view needs a project_id.")


async def _validate_scope(db: AsyncSession, user: User, project_id: int | None) -> None:
    # Visibility first: an invisible project (including one under a deleted
    # project/workspace) is indistinguishable from a missing one, so scope
    # validation can never oracle project existence (same 422 either way).
    if project_id is None:
        return
    if await get_accessible_project(db, user, project_id) is None:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "project_id",
            "That project does not exist.",
        )


async def _visible_view(db: AsyncSession, user: User, view_id: int) -> SavedFilter:
    """A view the caller may read: own, or project-shared in a visible project.

    Everything else is the uniform 404, never an oracle for another user's
    private view or an invisible project's shared one.
    """
    row = await db.get(SavedFilter, view_id)
    if row is None:
        raise not_found("Saved view")
    if row.user_id == user.id:
        return row
    if row.sharing == "project" and row.project_id is not None:
        if await get_accessible_project(db, user, row.project_id) is not None:
            return row
    raise not_found("Saved view")


async def _view_for_write(db: AsyncSession, user: User, view_id: int) -> SavedFilter:
    """Lock a view for update; owner or project admin+ only.

    Row lock first so concurrent PATCHes serialise on the version counter:
    without it both could read version N and the second would silently win.
    """
    row = await db.scalar(select(SavedFilter).where(SavedFilter.id == view_id).with_for_update())
    if row is None:
        raise not_found("Saved view")
    if row.user_id == user.id:
        return row
    if row.sharing == "project" and row.project_id is not None:
        pair = await get_accessible_project(db, user, row.project_id)
        if pair is None:
            raise not_found("Saved view")
        if not has_role(pair[1], "admin"):
            raise forbidden()
        return row
    raise not_found("Saved view")


async def _default_view_ids(db: AsyncSession, user_id: int) -> dict[int, int]:
    """project_id -> view_id for the caller's defaults."""
    rows = await db.execute(
        select(SavedViewDefault.project_id, SavedViewDefault.view_id).where(
            SavedViewDefault.user_id == user_id
        )
    )
    return {int(project_id): int(view_id) for project_id, view_id in rows.all()}


async def _is_default(db: AsyncSession, user_id: int, row: SavedFilter) -> bool:
    if row.project_id is None:
        return False
    stored = await db.get(SavedViewDefault, (user_id, row.project_id))
    return stored is not None and stored.view_id == row.id


async def _reconcile_defaults(
    db: AsyncSession,
    *,
    view_id: int,
    owner_id: int,
    project_id: int | None,
    sharing: str,
) -> None:
    """Drop default rows a rescoped or privatised view can no longer back.

    Defaults are a per-user overlay, so this never touches the view itself;
    a stale row would otherwise silently claim a default for the old project
    (or for another user after the view became private).
    """
    stale = delete(SavedViewDefault).where(SavedViewDefault.view_id == view_id)
    if project_id is not None:
        stale = stale.where(SavedViewDefault.project_id != project_id)
    await db.execute(stale)
    if sharing == "private":
        await db.execute(
            delete(SavedViewDefault).where(
                SavedViewDefault.view_id == view_id,
                SavedViewDefault.user_id != owner_id,
            )
        )


async def _owner_name(db: AsyncSession, user_id: int) -> str | None:
    name = await db.scalar(select(User.display_name).where(User.id == user_id))
    return None if name is None else str(name)


async def _read(
    db: AsyncSession, user: User, row: SavedFilter, *, owner_name: str | None = None
) -> SavedFilterRead:
    return saved_filter_read(
        row,
        owner_display_name=owner_name
        if owner_name is not None
        else await _owner_name(db, row.user_id),
        is_default=await _is_default(db, user.id, row),
    )


async def list_saved_filters(
    db: AsyncSession, user: User, project_id: int | None = None
) -> Items[SavedFilterRead]:
    """Views the caller can read: their own plus project-shared ones.

    With ``project_id`` the result is scoped to that project (a caller's
    global view has a null scope and is therefore not part of a project
    listing, matching the pre-view behaviour).
    """
    shared = and_(
        SavedFilter.sharing == "project",
        SavedFilter.project_id.in_(visible_project_id_select(user)),
    )
    stmt = select(SavedFilter).where(or_(SavedFilter.user_id == user.id, shared))
    if project_id is not None:
        stmt = stmt.where(SavedFilter.project_id == project_id)
    rows = list((await db.scalars(stmt.order_by(SavedFilter.name, SavedFilter.id))).all())
    owner_ids = {row.user_id for row in rows}
    names: dict[int, str] = {}
    if owner_ids:
        pairs = await db.execute(select(User.id, User.display_name).where(User.id.in_(owner_ids)))
        names = {int(user_id): str(name) for user_id, name in pairs.all()}
    defaults = await _default_view_ids(db, user.id)
    return Items(
        items=[
            saved_filter_read(
                row,
                owner_display_name=names.get(row.user_id),
                is_default=row.project_id is not None and defaults.get(row.project_id) == row.id,
            )
            for row in rows
        ]
    )


async def create_saved_filter(
    db: AsyncSession, user: User, payload: SavedFilterCreate
) -> SavedFilterRead:
    """Store a new view for the caller."""
    criteria = validate_criteria(payload.criteria)
    sort = validate_sort(payload.sort)
    group_by = validate_group_by(payload.group_by)
    columns = validate_visible_columns(payload.visible_columns)
    _check_sharing(payload.sharing, payload.project_id)
    await _validate_scope(db, user, payload.project_id)
    row = SavedFilter(
        user_id=user.id,
        name=payload.name,
        project_id=payload.project_id,
        criteria=criteria,
        layout=payload.layout,
        sort=sort,
        group_by=group_by,
        visible_columns=columns,
        sharing=payload.sharing,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return await _read(db, user, row, owner_name=user.display_name)


async def get_saved_filter(db: AsyncSession, user: User, filter_id: int) -> SavedFilterRead:
    """One readable view (others' private views are 404)."""
    return await _read(db, user, await _visible_view(db, user, filter_id))


async def update_saved_filter(
    db: AsyncSession, user: User, filter_id: int, payload: SavedFilterPatch
) -> SavedFilterRead:
    """Patch a view; ``version`` (when sent) must match or it is a 409."""
    row = await _view_for_write(db, user, filter_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("version") is not None and data["version"] != row.version:
        raise conflict(
            "version_conflict",
            "This view changed on the server; reload it and retry.",
        )
    data.pop("version", None)
    changed = False
    if "name" in data:
        if data["name"] is None:
            raise _invalid_field("name", "Input should be a string.")
        name = str(data["name"])
        if name != row.name:
            row.name = name
            changed = True
    previous_project_id = row.project_id
    previous_sharing = row.sharing
    project_id = row.project_id
    if "project_id" in data:
        project_id = data["project_id"]
        await _validate_scope(db, user, project_id)
    sharing = row.sharing
    if data.get("sharing") is not None:
        sharing = str(data["sharing"])
    _check_sharing(sharing, project_id)
    if "project_id" in data and data["project_id"] != row.project_id:
        row.project_id = project_id
        changed = True
    if data.get("sharing") is not None and data["sharing"] != row.sharing:
        row.sharing = sharing
        changed = True
    if "criteria" in data:
        if data["criteria"] is None:
            raise _invalid("Criteria must be an object.")
        criteria = validate_criteria(data["criteria"])
        if criteria != row.criteria:
            row.criteria = criteria
            changed = True
    if data.get("layout") is not None and data["layout"] != row.layout:
        row.layout = str(data["layout"])
        changed = True
    if "sort" in data:
        sort = validate_sort(data["sort"])
        if sort != row.sort:
            row.sort = sort
            changed = True
    if "group_by" in data:
        group = validate_group_by(data["group_by"])
        if group != row.group_by:
            row.group_by = group
            changed = True
    if "visible_columns" in data:
        columns = validate_visible_columns(data["visible_columns"])
        if columns != list(row.visible_columns or []):
            row.visible_columns = columns
            changed = True
    if project_id != previous_project_id or sharing != previous_sharing:
        await _reconcile_defaults(
            db,
            view_id=row.id,
            owner_id=row.user_id,
            project_id=project_id,
            sharing=sharing,
        )
    if changed:
        row.version += 1
    await db.commit()
    await db.refresh(row)
    return await _read(db, user, row)


async def delete_saved_filter(db: AsyncSession, user: User, filter_id: int) -> None:
    """Delete a view (owner or project admin+); defaults cascade in the DB."""
    row = await _view_for_write(db, user, filter_id)
    await db.delete(row)
    await db.commit()
    return None


async def set_default_view(db: AsyncSession, user: User, filter_id: int) -> SavedFilterRead:
    """Make a project-scoped view the caller's default for that project."""
    row = await _visible_view(db, user, filter_id)
    if row.project_id is None:
        raise _invalid_field("project_id", "Only a project-scoped view can be a default.")
    # Upsert instead of read-then-insert: two concurrent PUTs for a project
    # with no default row must both succeed (last write wins), not race a
    # primary-key violation.
    statement = (
        pg_insert(SavedViewDefault)
        .values(user_id=user.id, project_id=row.project_id, view_id=row.id)
        .on_conflict_do_update(
            index_elements=[SavedViewDefault.user_id, SavedViewDefault.project_id],
            set_={"view_id": row.id, "updated_at": func.now()},
        )
    )
    await db.execute(statement)
    await db.commit()
    return await _read(db, user, row)


async def clear_default_view(db: AsyncSession, user: User, filter_id: int) -> None:
    """Clear the caller's default when it points at this view."""
    row = await _visible_view(db, user, filter_id)
    if row.project_id is None:
        return
    stored = await db.get(SavedViewDefault, (user.id, row.project_id))
    if stored is not None and stored.view_id == row.id:
        await db.delete(stored)
        await db.commit()
    return None

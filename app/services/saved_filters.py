"""Saved filters service: per-user stored task-filter criteria.

A saved filter is a named, privately-owned criteria dict plus an optional
project scope. There is deliberately no execution endpoint: clients replay
criteria against the existing list endpoints. Criteria are validated
server-side on every write (unknown keys or wrong types are a 422) and
normalised (null-valued keys dropped) before storage. Other users'
filters are indistinguishable from missing ones (404). This module owns
the validation and persistence that used to live in the router; the
router in app.api.saved_filters only translates HTTP.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import not_found, validation_error
from app.models import TASK_CATEGORIES, SavedFilter, User
from app.schemas.common import Items
from app.schemas.saved_filters import (
    SavedFilterCreate,
    SavedFilterPatch,
    SavedFilterRead,
    saved_filter_read,
)
from app.services.authz import get_accessible_project
from app.vocabularies import DUE_FILTERS, TASK_PRIORITIES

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
        # EAB82 custom-field filters.
        "custom_field_id",
        "custom_field_value",
        "custom_field_empty",
        "custom_sort",
    }
)
_DATE_KEYS = frozenset({"due_before", "due_after", "start_before", "start_after"})
_USER_FILTER_KEYS = frozenset({"assignee_id", "created_by", "watcher"})
_CUSTOM_SORT = re.compile(r"^[1-9]\d*:(asc|desc)$")


def _invalid(detail: str) -> Exception:
    return validation_error(
        "validation_error",
        "Request validation failed.",
        "criteria",
        detail,
    )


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


async def _own_filter(db: AsyncSession, user_id: int, filter_id: int) -> SavedFilter:
    row = await db.scalar(
        select(SavedFilter).where(SavedFilter.id == filter_id, SavedFilter.user_id == user_id)
    )
    if row is None:
        raise not_found("Saved filter")
    return row


async def list_saved_filters(
    db: AsyncSession, user: User, project_id: int | None = None
) -> Items[SavedFilterRead]:
    """The caller's saved filters (optionally only those scoped to a project)."""
    stmt = (
        select(SavedFilter)
        .where(SavedFilter.user_id == user.id)
        .order_by(SavedFilter.name, SavedFilter.id)
    )
    if project_id is not None:
        stmt = stmt.where(SavedFilter.project_id == project_id)
    rows = list((await db.scalars(stmt)).all())
    return Items(items=[saved_filter_read(row) for row in rows])


async def create_saved_filter(
    db: AsyncSession, user: User, payload: SavedFilterCreate
) -> SavedFilterRead:
    """Store a new saved filter for the caller."""
    criteria = validate_criteria(payload.criteria)
    await _validate_scope(db, user, payload.project_id)
    row = SavedFilter(
        user_id=user.id,
        name=payload.name,
        project_id=payload.project_id,
        criteria=criteria,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return saved_filter_read(row)


async def get_saved_filter(db: AsyncSession, user: User, filter_id: int) -> SavedFilterRead:
    """One of the caller's saved filters (others' filters are 404)."""
    row = await _own_filter(db, user.id, filter_id)
    return saved_filter_read(row)


async def update_saved_filter(
    db: AsyncSession, user: User, filter_id: int, payload: SavedFilterPatch
) -> SavedFilterRead:
    """Rename, rescope, or replace criteria (explicit null clears the scope)."""
    row = await _own_filter(db, user.id, filter_id)
    data = payload.model_dump(exclude_unset=True)
    if "name" in data:
        if data["name"] is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "name",
                "Input should be a string.",
            )
        row.name = data["name"]
    if "project_id" in data:
        await _validate_scope(db, user, data["project_id"])
        row.project_id = data["project_id"]
    if "criteria" in data:
        if data["criteria"] is None:
            raise _invalid("Criteria must be an object.")
        row.criteria = validate_criteria(data["criteria"])
    await db.commit()
    await db.refresh(row)
    return saved_filter_read(row)


async def delete_saved_filter(db: AsyncSession, user: User, filter_id: int) -> None:
    """Delete one of the caller's saved filters (others' filters are 404)."""
    row = await _own_filter(db, user.id, filter_id)
    await db.delete(row)
    await db.commit()
    return None

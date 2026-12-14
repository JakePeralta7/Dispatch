"""Saved filters: per-user stored task-filter criteria (Task 12).

A saved filter is a named, privately-owned criteria dict plus an optional
project scope. There is deliberately no execution endpoint: clients replay
``criteria`` against the existing list endpoints (the project task list
gains ``tag_id``/``status_category`` for exactly this). Criteria are
validated server-side on every write (unknown keys or wrong types are a
422) and normalised (null-valued keys dropped) before storage. Other
users' filters are indistinguishable from missing ones (404).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Caller, DbSession
from app.api.errors import not_found, validation_error
from app.api.schemas.common import Items
from app.api.schemas.saved_filters import (
    SavedFilterCreate,
    SavedFilterPatch,
    SavedFilterRead,
    saved_filter_read,
)
from app.models import SavedFilter, User
from app.services.authz import get_accessible_project

router = APIRouter(tags=["saved-filters"])

_DUE_VALUES = ("overdue", "today", "week", "none")
_CATEGORY_VALUES = ("todo", "in_progress", "done")
_CRITERIA_KEYS = frozenset(
    {"status_ids", "status_category", "assignee_id", "project_ids", "tag_ids", "due", "q"}
)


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
        elif key == "status_category":
            if value not in _CATEGORY_VALUES:
                raise _invalid("status_category must be one of todo, in_progress, done.")
            normalized[key] = value
        elif key == "assignee_id":
            if value == "me":
                normalized[key] = "me"
            elif type(value) is int:
                normalized[key] = value
            else:
                raise _invalid('assignee_id must be an integer id or "me".')
        elif key == "due":
            if value not in _DUE_VALUES:
                raise _invalid("due must be one of overdue, today, week, none.")
            normalized[key] = value
        elif key == "q":
            if not isinstance(value, str):
                raise _invalid("q must be a string.")
            normalized[key] = value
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


@router.get("/saved-filters", response_model=Items[SavedFilterRead])
async def list_saved_filters(
    db: DbSession, current: Caller, project_id: int | None = None
) -> Items[SavedFilterRead]:
    """The caller's saved filters (optionally only those scoped to a project)."""
    stmt = (
        select(SavedFilter)
        .where(SavedFilter.user_id == current.user.id)
        .order_by(SavedFilter.name, SavedFilter.id)
    )
    if project_id is not None:
        stmt = stmt.where(SavedFilter.project_id == project_id)
    rows = list((await db.scalars(stmt)).all())
    return Items(items=[saved_filter_read(row) for row in rows])


@router.post("/saved-filters", response_model=SavedFilterRead, status_code=201)
async def create_saved_filter(
    payload: SavedFilterCreate, db: DbSession, current: Caller
) -> SavedFilterRead:
    """Store a new saved filter for the caller."""
    criteria = validate_criteria(payload.criteria)
    await _validate_scope(db, current.user, payload.project_id)
    row = SavedFilter(
        user_id=current.user.id,
        name=payload.name,
        project_id=payload.project_id,
        criteria=criteria,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return saved_filter_read(row)


@router.get("/saved-filters/{filter_id}", response_model=SavedFilterRead)
async def get_saved_filter(filter_id: int, db: DbSession, current: Caller) -> SavedFilterRead:
    """One of the caller's saved filters (others' filters are 404)."""
    row = await _own_filter(db, current.user.id, filter_id)
    return saved_filter_read(row)


@router.patch("/saved-filters/{filter_id}", response_model=SavedFilterRead)
async def update_saved_filter(
    filter_id: int, payload: SavedFilterPatch, db: DbSession, current: Caller
) -> SavedFilterRead:
    """Rename, rescope, or replace criteria (explicit null clears the scope)."""
    row = await _own_filter(db, current.user.id, filter_id)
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
        await _validate_scope(db, current.user, data["project_id"])
        row.project_id = data["project_id"]
    if "criteria" in data:
        if data["criteria"] is None:
            raise _invalid("Criteria must be an object.")
        row.criteria = validate_criteria(data["criteria"])
    await db.commit()
    await db.refresh(row)
    return saved_filter_read(row)


@router.delete("/saved-filters/{filter_id}", status_code=204)
async def delete_saved_filter(filter_id: int, db: DbSession, current: Caller) -> Response:
    """Delete one of the caller's saved filters (others' filters are 404)."""
    row = await _own_filter(db, current.user.id, filter_id)
    await db.delete(row)
    await db.commit()
    return Response(status_code=204)

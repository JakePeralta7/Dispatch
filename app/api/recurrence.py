"""Recurrence sub-resource routes for one task."""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.recurrence import RecurrenceRead, RecurrenceUpsert
from app.services import recurrence as recurrence_service

router = APIRouter(tags=["recurrence"])


@router.get("/tasks/{task_id}/recurrence", response_model=RecurrenceRead)
async def get_recurrence(task_id: int, db: DbSession, current: Caller) -> RecurrenceRead:
    """The task's recurrence rule (viewer+); 404 when it has none."""
    return await recurrence_service.get_recurrence(db, current.user, task_id)


@router.put("/tasks/{task_id}/recurrence", response_model=RecurrenceRead)
async def upsert_recurrence(
    task_id: int, payload: RecurrenceUpsert, db: DbSession, current: Caller
) -> RecurrenceRead:
    """Create or replace the rule (member+); ``version`` is the task's."""
    return await recurrence_service.upsert_recurrence(db, current.user, task_id, payload)


@router.delete("/tasks/{task_id}/recurrence", status_code=204)
async def delete_recurrence(
    task_id: int,
    db: DbSession,
    current: Caller,
    version: int = Query(ge=1),
) -> Response:
    """Remove the rule (member+), version-checked against the task."""
    await recurrence_service.delete_recurrence(db, current.user, task_id, version=version)
    return Response(status_code=204)

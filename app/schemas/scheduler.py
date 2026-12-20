"""Scheduler job and status read models (admin visibility only)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.models import SchedulerJob
from app.vocabularies import SchedulerJobStatus as SchedulerJobStatus


class SchedulerJobRead(BaseModel):
    id: int
    kind: str
    status: SchedulerJobStatus
    run_at: datetime
    payload: dict[str, object]
    idempotency_key: str | None
    attempts: int
    max_attempts: int
    last_error: str | None
    locked_at: datetime | None
    locked_by: str | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime


def scheduler_job_read(job: SchedulerJob) -> SchedulerJobRead:
    return SchedulerJobRead(
        id=job.id,
        kind=job.kind,
        status=job.status,  # type: ignore[arg-type]
        run_at=job.run_at,
        payload=dict(job.payload or {}),
        idempotency_key=job.idempotency_key,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        last_error=job.last_error,
        locked_at=job.locked_at,
        locked_by=job.locked_by,
        finished_at=job.finished_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


class SchedulerStatusRead(BaseModel):
    enabled: bool
    running: bool
    leader: bool
    last_tick_at: datetime | None
    pending: int
    running_jobs: int
    succeeded: int
    failed: int
    dead_letter: int

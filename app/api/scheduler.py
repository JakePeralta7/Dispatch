"""Instance-admin scheduler visibility: status, job list and dead-letter retry.

Bearer tokens are forbidden on /admin routes by the existing auth policy, so
these are session-only like the other admin endpoints (and therefore not
mirrored into the MCP server).
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from app.api.deps import DbSession, InstanceAdminCaller
from app.errors import conflict, validation_error
from app.models import SchedulerJob, utcnow
from app.scheduler import SchedulerState, job_counts
from app.schemas.common import Items
from app.schemas.scheduler import SchedulerJobRead, SchedulerStatusRead, scheduler_job_read
from app.vocabularies import SCHEDULER_JOB_STATUSES

router = APIRouter(tags=["admin"])

_MAX_LIMIT = 200


@router.get("/admin/scheduler/status", response_model=SchedulerStatusRead)
async def scheduler_status(
    request: Request, db: DbSession, current: InstanceAdminCaller
) -> SchedulerStatusRead:
    """Loop state plus bounded job counts (instance admins only)."""
    settings = getattr(request.app.state, "settings", None)
    state = getattr(request.app.state, "scheduler_state", None)
    task = getattr(request.app.state, "scheduler_task", None)
    counts = await job_counts(db)
    return SchedulerStatusRead(
        enabled=bool(getattr(settings, "scheduler_enabled", False)),
        running=task is not None and not task.done(),
        leader=bool(getattr(state, "leader", False))
        if isinstance(state, SchedulerState)
        else False,
        last_tick_at=getattr(state, "last_tick_at", None) if state is not None else None,
        pending=counts.get("pending", 0),
        running_jobs=counts.get("running", 0),
        succeeded=counts.get("succeeded", 0),
        failed=counts.get("failed", 0),
        dead_letter=counts.get("dead_letter", 0),
    )


@router.get("/admin/scheduler/jobs", response_model=Items[SchedulerJobRead])
async def list_scheduler_jobs(
    db: DbSession,
    current: InstanceAdminCaller,
    status: str | None = None,
    kind: str | None = None,
    limit: int = Query(default=50, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[SchedulerJobRead]:
    """Newest-first job history with optional status/kind filters."""
    if status is not None and status not in SCHEDULER_JOB_STATUSES:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "status",
            "Use one of: " + ", ".join(SCHEDULER_JOB_STATUSES) + ".",
        )
    stmt = select(SchedulerJob)
    if status is not None:
        stmt = stmt.where(SchedulerJob.status == status)
    if kind is not None:
        stmt = stmt.where(SchedulerJob.kind == kind)
    jobs = (
        await db.scalars(
            stmt.order_by(SchedulerJob.id.desc()).offset(offset).limit(min(limit, _MAX_LIMIT))
        )
    ).all()
    return Items(items=[scheduler_job_read(job) for job in jobs])


@router.post("/admin/scheduler/jobs/{job_id}/retry", response_model=SchedulerJobRead)
async def retry_scheduler_job(
    job_id: int, db: DbSession, current: InstanceAdminCaller
) -> SchedulerJobRead:
    """Requeue a failed or dead-letter job with a fresh attempt budget."""
    job = await db.scalar(select(SchedulerJob).where(SchedulerJob.id == job_id).with_for_update())
    if job is None:
        from app.errors import not_found

        raise not_found("Scheduler job")
    if job.status not in {"failed", "dead_letter"}:
        raise conflict("job_not_retryable", "Only failed or dead-letter jobs can be retried.")
    job.status = "pending"
    job.run_at = utcnow()
    job.attempts = 0
    job.locked_at = None
    job.locked_by = None
    job.finished_at = None
    await db.commit()
    return scheduler_job_read(job)

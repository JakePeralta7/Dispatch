"""Time tracking service: entries, timers, task totals, weekly timesheets.

Privacy and authorization model (documented in docs/time-tracking.md):

* every entry lives in a task's project/workspace and is scoped by
  ``visible_project_id_select`` (invisible project -> 404);
* an entry is private to its owner; other users read/modify it only through
  an effective project admin+ role (``admin_project_id_select``), and
  non-admins get the uniform 404 for someone else's entry;
* task totals and the task's ``time_tracked_seconds`` field are aggregates
  visible to project viewers (no per-user detail is leaked);
* a timesheet is private to its user; workspace admins+ read and review other
  users' timesheets (workspace non-members see 404, visible non-admin users
  get 403), and nobody may review their own timesheet.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, conflict, forbidden, not_found, validation_error
from app.models import (
    NotificationPreference,
    Project,
    Task,
    TimeEntry,
    Timesheet,
    User,
    Workspace,
)
from app.models.time_tracking import MAX_ENTRY_SECONDS, MAX_WEEK_ENTRIES, monday_of
from app.schemas.common import Items
from app.schemas.time_tracking import (
    RunningTimerRead,
    TaskTimeSummaryRead,
    TimeEntryCreate,
    TimeEntryPatch,
    TimeEntryRead,
    TimerStart,
    TimerStop,
    TimesheetAction,
    TimesheetRead,
    TimesheetReview,
    TimesheetSummaryRead,
    time_entry_read,
)
from app.services.authz import (
    admin_project_id_select,
    get_accessible_project,
    has_role,
    require_project_role,
    require_workspace_role,
    visible_project_id_select,
)
from app.vocabularies import TIMESHEET_STATUSES

#: A list/export range may not exceed one year (inclusive 366 days).
MAX_RANGE_DAYS = 366
#: Hard cap on rows one CSV export may render.
MAX_EXPORT_ROWS = 10000
#: Latest local work date whose ISO week ends inside Python's calendar (the
#: Monday + 6 days week_end computation must not overflow date.max).
MAX_TRACKED_DATE = date.max - timedelta(days=7)
#: Default and hard cap for entry/timesheet list endpoints.
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_TIMESHEET_LIST_LIMIT = 500


def _now() -> datetime:
    """Current UTC time (module-level seam for tests)."""
    from app.models.base import utcnow

    return utcnow()


def _invalid(field: str, detail: str, code: str = "validation_error") -> AppError:
    return validation_error(code, "Request validation failed.", field, detail)


def _version_conflict(
    message: str = "This resource changed on the server; reload and retry.",
) -> AppError:
    return conflict("version_conflict", message)


def _require_monday(week_start: date) -> None:
    if week_start.isoweekday() != 1:
        raise _invalid("week_start", "week_start must be a Monday (YYYY-MM-DD).")
    if week_start > MAX_TRACKED_DATE - timedelta(days=6):
        raise _invalid("week_start", "Week start is too far in the future.")


def _validate_work_date(day: date) -> None:
    if day > MAX_TRACKED_DATE:
        raise _invalid("work_date", "work_date is too far in the future.")


def _validate_range(date_from: date | None, date_to: date | None) -> None:
    if date_from is not None and date_to is not None:
        if date_from > date_to:
            raise _invalid("date_to", "to_date must not be before from_date.")
        # Inclusive span: both endpoints count toward the 366-day cap.
        if (date_to - date_from).days > MAX_RANGE_DAYS - 1:
            raise _invalid(
                "date_to", f"Date range may span at most {MAX_RANGE_DAYS} days inclusive."
            )


async def _today_in_user_timezone(db: AsyncSession, user: User) -> date:
    zone_name = await db.scalar(
        select(NotificationPreference.timezone).where(NotificationPreference.user_id == user.id)
    )
    try:
        zone = ZoneInfo(str(zone_name)) if zone_name else ZoneInfo("UTC")
    except ZoneInfoNotFoundError, ValueError:
        zone = ZoneInfo("UTC")
    return datetime.now(zone).date()


def _live_task_select():
    """Live task ids (soft-deleted tasks never surface through time routes)."""
    return select(Task.id).where(Task.deleted_at.is_(None))


def _live_project_select():
    """Live project ids in live workspaces (soft-deleted parents are hidden)."""
    return (
        select(Project.id)
        .join(Workspace, Workspace.id == Project.workspace_id)
        .where(Project.deleted_at.is_(None), Workspace.deleted_at.is_(None))
    )


def _readable_entry_condition(user: User):
    """Entries the caller may read: own in visible projects, all where admin+."""
    return and_(
        TimeEntry.project_id.in_(visible_project_id_select(user)),
        TimeEntry.task_id.in_(_live_task_select()),
        or_(
            TimeEntry.user_id == user.id,
            TimeEntry.project_id.in_(admin_project_id_select(user)),
        ),
    )


async def _lock_week(
    db: AsyncSession, *, user_id: int, workspace_id: int, week_start: date
) -> None:
    """Take a transaction-scoped advisory lock for one user/workspace/week.

    Every entry/timer write and every submit/withdraw/review path acquires
    this lock before reading the week's timesheet state or entries, closing
    the check-then-write race without locking a missing timesheet row.
    """
    key = f"{user_id}:{workspace_id}:{week_start.isoformat()}"
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('time_week'), hashtext(:key))"),
        {"key": key},
    )


async def _lock_weeks(db: AsyncSession, specs: Sequence[tuple[int, int, date]]) -> None:
    """Lock several (user, workspace, week) keys in deterministic order."""
    ordered = sorted(
        {(user_id, workspace_id, monday_of(day)) for user_id, workspace_id, day in specs},
        key=lambda item: (item[0], item[1], item[2]),
    )
    for user_id, workspace_id, week_start in ordered:
        await _lock_week(db, user_id=user_id, workspace_id=workspace_id, week_start=week_start)


async def _authorize_entry(
    db: AsyncSession,
    user: User,
    entry: TimeEntry,
    *,
    write: bool,
) -> str:
    """Resolve visibility/role for one entry; others' private entries are 404."""
    pair = await get_accessible_project(db, user, entry.project_id)
    if pair is None:
        raise not_found("Time entry")
    task = await db.get(Task, entry.task_id)
    if task is None or task.deleted_at is not None:
        raise not_found("Time entry")
    _project, role = pair
    if entry.user_id == user.id:
        if write and not has_role(role, "member"):
            raise forbidden()
        return role
    if not has_role(role, "admin"):
        raise not_found("Time entry")
    return role


async def _locked_week_status(
    db: AsyncSession, *, user_id: int, workspace_id: int, day: date
) -> str | None:
    status = await db.scalar(
        select(Timesheet.status).where(
            Timesheet.user_id == user_id,
            Timesheet.workspace_id == workspace_id,
            Timesheet.week_start == monday_of(day),
            Timesheet.status.in_(("submitted", "approved")),
        )
    )
    return None if status is None else str(status)


async def _ensure_week_unlocked(
    db: AsyncSession, *, user_id: int, workspace_id: int, day: date
) -> None:
    status = await _locked_week_status(db, user_id=user_id, workspace_id=workspace_id, day=day)
    if status is not None:
        raise conflict(
            "timesheet_locked",
            f"This week's timesheet is {status}; withdraw or reopen it before editing time.",
        )


async def _ensure_week_capacity(
    db: AsyncSession,
    *,
    user_id: int,
    workspace_id: int,
    week_start: date,
    field: str = "work_date",
    exclude_entry_id: int | None = None,
) -> None:
    """Bound entries per user/workspace/week (parse/timesheet/CSV safety)."""
    stmt = (
        select(func.count())
        .select_from(TimeEntry)
        .where(
            TimeEntry.user_id == user_id,
            TimeEntry.workspace_id == workspace_id,
            TimeEntry.work_date >= week_start,
            TimeEntry.work_date <= week_start + timedelta(days=6),
            TimeEntry.project_id.in_(_live_project_select()),
            TimeEntry.task_id.in_(_live_task_select()),
        )
    )
    if exclude_entry_id is not None:
        stmt = stmt.where(TimeEntry.id != exclude_entry_id)
    count = await db.scalar(stmt)
    if int(count or 0) >= MAX_WEEK_ENTRIES:
        raise validation_error(
            "week_entry_limit",
            f"A week can have at most {MAX_WEEK_ENTRIES} entries.",
            field,
            "Delete an entry or log time in a different week.",
        )


async def _entry_reads(
    db: AsyncSession, entries: Sequence[TimeEntry], *, caller: User | None = None
) -> list[TimeEntryRead]:
    if not entries:
        return []
    task_ids = {entry.task_id for entry in entries}
    user_ids = {entry.user_id for entry in entries}
    roles: dict[int, str | None] = {}
    if caller is not None:
        for project_id in {entry.project_id for entry in entries}:
            pair = await get_accessible_project(db, caller, project_id)
            roles[project_id] = pair[1] if pair is not None else None
    task_rows = (
        await db.execute(
            select(Task.id, Task.title, Project.key_prefix, Task.task_number)
            .join(Project, Project.id == Task.project_id)
            .where(Task.id.in_(task_ids), Task.deleted_at.is_(None))
        )
    ).all()
    tasks = {
        int(task_id): (f"{prefix}-{number}", str(title))
        for task_id, title, prefix, number in task_rows
    }
    user_rows = (
        await db.execute(select(User.id, User.display_name).where(User.id.in_(user_ids)))
    ).all()
    names = {int(user_id): str(name) for user_id, name in user_rows}
    reads: list[TimeEntryRead] = []
    for entry in entries:
        key, title = tasks.get(entry.task_id, (None, None))
        can_edit = False
        if caller is not None:
            role = roles.get(entry.project_id)
            if entry.user_id == caller.id:
                can_edit = has_role(role, "member")
            else:
                can_edit = has_role(role, "admin")
        reads.append(
            time_entry_read(
                entry,
                user_display_name=names.get(entry.user_id),
                task_key=key,
                task_title=title,
                can_edit=can_edit,
            )
        )
    return reads


async def _entry_read(
    db: AsyncSession, entry: TimeEntry, *, caller: User | None = None
) -> TimeEntryRead:
    return (await _entry_reads(db, [entry], caller=caller))[0]


async def _fetch_entry(db: AsyncSession, entry_id: int) -> TimeEntry:
    entry = await db.get(TimeEntry, entry_id)
    if entry is None:
        raise not_found("Time entry")
    return entry


async def _get_entry_for_read(db: AsyncSession, user: User, entry_id: int) -> TimeEntry:
    entry = await _fetch_entry(db, entry_id)
    await _authorize_entry(db, user, entry, write=False)
    return entry


# --- entries and timers --------------------------------------------------------


async def list_entries(
    db: AsyncSession,
    user: User,
    *,
    task_id: int | None = None,
    project_id: int | None = None,
    user_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    running: bool | None = None,
    billable: bool | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> Items[TimeEntryRead]:
    """List readable time entries (own plus admin-visible project entries)."""
    _validate_range(date_from, date_to)
    stmt = select(TimeEntry).where(_readable_entry_condition(user))
    if task_id is not None:
        # Resolve through the task so an invisible task is the uniform 404.
        from app.services.tasks.core import resolve_task

        task, _project, _role = await resolve_task(db, user, task_id)
        stmt = stmt.where(TimeEntry.task_id == task.id)
    if project_id is not None:
        await require_project_role(db, user, project_id, "viewer")
        stmt = stmt.where(TimeEntry.project_id == project_id)
    if user_id is not None:
        stmt = stmt.where(TimeEntry.user_id == user_id)
    if date_from is not None:
        stmt = stmt.where(TimeEntry.work_date >= date_from)
    if date_to is not None:
        stmt = stmt.where(TimeEntry.work_date <= date_to)
    if running is True:
        stmt = stmt.where(TimeEntry.started_at.is_not(None), TimeEntry.ended_at.is_(None))
    elif running is False:
        stmt = stmt.where(or_(TimeEntry.started_at.is_(None), TimeEntry.ended_at.is_not(None)))
    if billable is not None:
        stmt = stmt.where(TimeEntry.billable.is_(billable))
    rows = (
        await db.scalars(
            stmt.order_by(TimeEntry.work_date.desc(), TimeEntry.id.desc())
            .offset(offset)
            .limit(min(limit, MAX_LIST_LIMIT))
        )
    ).all()
    return Items(items=await _entry_reads(db, list(rows), caller=user))


async def get_entry(db: AsyncSession, user: User, entry_id: int) -> TimeEntryRead:
    entry = await _get_entry_for_read(db, user, entry_id)
    return await _entry_read(db, entry, caller=user)


async def create_entry(
    db: AsyncSession, user: User, task_id: int, payload: TimeEntryCreate
) -> TimeEntryRead:
    from app.services.tasks.core import resolve_task

    task, project, _role = await resolve_task(db, user, task_id, minimum="member")
    _validate_work_date(payload.work_date)
    week_start = monday_of(payload.work_date)
    await _lock_week(db, user_id=user.id, workspace_id=project.workspace_id, week_start=week_start)
    await _ensure_week_unlocked(
        db, user_id=user.id, workspace_id=project.workspace_id, day=payload.work_date
    )
    await _ensure_week_capacity(
        db,
        user_id=user.id,
        workspace_id=project.workspace_id,
        week_start=week_start,
        field="work_date",
    )
    entry = TimeEntry(
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=task.id,
        user_id=user.id,
        work_date=payload.work_date,
        description=payload.description,
        billable=payload.billable,
        started_at=None,
        ended_at=None,
        duration_seconds=payload.duration_seconds,
        version=1,
    )
    db.add(entry)
    await db.commit()
    await db.refresh(entry)
    return await _entry_read(db, entry, caller=user)


async def _any_running_timer_for_user(db: AsyncSession, user_id: int) -> TimeEntry | None:
    return await db.scalar(
        select(TimeEntry).where(
            TimeEntry.user_id == user_id,
            TimeEntry.started_at.is_not(None),
            TimeEntry.ended_at.is_(None),
        )
    )


async def _running_timer_for_user(db: AsyncSession, user: User) -> TimeEntry | None:
    """The caller's running timer when its project/task is currently visible."""
    return await db.scalar(
        select(TimeEntry).where(
            TimeEntry.user_id == user.id,
            TimeEntry.started_at.is_not(None),
            TimeEntry.ended_at.is_(None),
            TimeEntry.project_id.in_(visible_project_id_select(user)),
            TimeEntry.task_id.in_(_live_task_select()),
        )
    )


async def _entry_is_visible(db: AsyncSession, user: User, entry: TimeEntry) -> bool:
    pair = await get_accessible_project(db, user, entry.project_id)
    if pair is None:
        return False
    task = await db.get(Task, entry.task_id)
    return task is not None and task.deleted_at is None


def _close_orphan_timer(entry: TimeEntry) -> None:
    """Close an invisible running timer so a new timer can start."""
    assert entry.started_at is not None
    now = _now()
    if now <= entry.started_at:
        entry.duration_seconds = 1
        entry.ended_at = entry.started_at + timedelta(seconds=1)
    else:
        elapsed = int((now - entry.started_at).total_seconds())
        duration = min(MAX_ENTRY_SECONDS, max(1, elapsed))
        entry.duration_seconds = duration
        entry.ended_at = entry.started_at + timedelta(seconds=duration)
    entry.version += 1


async def get_running_timer(db: AsyncSession, user: User) -> RunningTimerRead:
    entry = await _running_timer_for_user(db, user)
    return RunningTimerRead(
        entry=None if entry is None else await _entry_read(db, entry, caller=user)
    )


async def start_timer(
    db: AsyncSession, user: User, task_id: int, payload: TimerStart
) -> TimeEntryRead:
    from app.services.tasks.core import resolve_task

    task, project, _role = await resolve_task(db, user, task_id, minimum="member")
    work_date = payload.work_date or await _today_in_user_timezone(db, user)
    _validate_work_date(work_date)
    week_start = monday_of(work_date)
    await _lock_week(db, user_id=user.id, workspace_id=project.workspace_id, week_start=week_start)
    existing = await _any_running_timer_for_user(db, user.id)
    if existing is not None:
        if await _entry_is_visible(db, user, existing):
            raise conflict(
                "timer_running",
                f"You already have a running timer (entry {existing.id}); stop it first.",
            )
        # The old timer's project/task is no longer visible: close it so the
        # per-user unique slot is free without exposing its details.
        _close_orphan_timer(existing)
        await db.flush()
    await _ensure_week_unlocked(
        db, user_id=user.id, workspace_id=project.workspace_id, day=work_date
    )
    await _ensure_week_capacity(
        db,
        user_id=user.id,
        workspace_id=project.workspace_id,
        week_start=week_start,
        field="work_date",
    )
    entry = TimeEntry(
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=task.id,
        user_id=user.id,
        work_date=work_date,
        description=payload.description,
        billable=payload.billable,
        started_at=_now(),
        ended_at=None,
        duration_seconds=None,
        version=1,
    )
    db.add(entry)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict(
            "timer_running", "You already have a running timer; stop it first."
        ) from None
    await db.refresh(entry)
    return await _entry_read(db, entry, caller=user)


async def _stop_entry_row(
    db: AsyncSession, entry: TimeEntry, payload: TimerStop | None, *, caller: User
) -> TimeEntryRead:
    if entry.started_at is None or entry.ended_at is not None:
        raise conflict("timer_not_running", "This timer is not running.")
    if payload is not None:
        if payload.version is not None and payload.version != entry.version:
            raise _version_conflict()
        if payload.description is not None:
            entry.description = payload.description
    now = _now()
    if now <= entry.started_at:
        raise _invalid(
            "started_at",
            "The server clock is before the timer start; cannot stop the timer.",
            "timer_clock_regression",
        )
    elapsed = int((now - entry.started_at).total_seconds())
    if elapsed > MAX_ENTRY_SECONDS:
        raise _invalid(
            "duration_seconds",
            "The timer has run longer than 24 hours; adjust or delete the entry instead.",
            "duration_too_long",
        )
    entry.ended_at = now
    entry.duration_seconds = max(1, elapsed)
    entry.version += 1
    await db.commit()
    await db.refresh(entry)
    return await _entry_read(db, entry, caller=caller)


async def stop_timer(db: AsyncSession, user: User, payload: TimerStop | None) -> TimeEntryRead:
    entry = await _running_timer_for_user(db, user)
    if entry is None:
        raise conflict("timer_not_running", "You have no running timer.")
    await _lock_week(
        db,
        user_id=entry.user_id,
        workspace_id=entry.workspace_id,
        week_start=monday_of(entry.work_date),
    )
    locked = await db.scalar(
        select(TimeEntry)
        .where(TimeEntry.id == entry.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise not_found("Time entry")
    return await _stop_entry_row(db, locked, payload, caller=user)


async def stop_entry(
    db: AsyncSession, user: User, entry_id: int, payload: TimerStop | None
) -> TimeEntryRead:
    entry = await db.get(TimeEntry, entry_id)
    if entry is None:
        raise not_found("Time entry")
    await _authorize_entry(db, user, entry, write=True)
    await _lock_week(
        db,
        user_id=entry.user_id,
        workspace_id=entry.workspace_id,
        week_start=monday_of(entry.work_date),
    )
    locked = await db.scalar(
        select(TimeEntry)
        .where(TimeEntry.id == entry_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise not_found("Time entry")
    await _authorize_entry(db, user, locked, write=True)
    return await _stop_entry_row(db, locked, payload, caller=user)


async def update_entry(
    db: AsyncSession, user: User, entry_id: int, payload: TimeEntryPatch
) -> TimeEntryRead:
    entry = await db.get(TimeEntry, entry_id)
    if entry is None:
        raise not_found("Time entry")
    await _authorize_entry(db, user, entry, write=True)
    data = payload.model_dump(exclude_unset=True)
    data.pop("version", None)
    if "work_date" in data:
        if data["work_date"] is None:
            raise _invalid("work_date", "Input should be a valid date.")
        _validate_work_date(data["work_date"])
    new_work_date = data.get("work_date", entry.work_date)
    if "billable" in data and data["billable"] is None:
        raise _invalid("billable", "Input should be a boolean.")
    await _lock_weeks(
        db,
        [
            (entry.user_id, entry.workspace_id, entry.work_date),
            (entry.user_id, entry.workspace_id, new_work_date),
        ],
    )
    locked = await db.scalar(
        select(TimeEntry)
        .where(TimeEntry.id == entry_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise not_found("Time entry")
    entry = locked
    await _authorize_entry(db, user, entry, write=True)
    if payload.version != entry.version:
        raise _version_conflict()
    await _ensure_week_unlocked(
        db, user_id=entry.user_id, workspace_id=entry.workspace_id, day=entry.work_date
    )
    await _ensure_week_unlocked(
        db, user_id=entry.user_id, workspace_id=entry.workspace_id, day=new_work_date
    )
    if new_work_date != entry.work_date:
        await _ensure_week_capacity(
            db,
            user_id=entry.user_id,
            workspace_id=entry.workspace_id,
            week_start=monday_of(new_work_date),
            field="work_date",
            exclude_entry_id=entry.id,
        )
    changed = False
    if "description" in data and data["description"] != entry.description:
        entry.description = data["description"]
        changed = True
    if "billable" in data and data["billable"] != entry.billable:
        entry.billable = bool(data["billable"])
        changed = True
    if new_work_date != entry.work_date:
        entry.work_date = new_work_date
        changed = True
    if "duration_seconds" in data:
        duration = data["duration_seconds"]
        if duration is None:
            raise _invalid(
                "duration_seconds", "duration_seconds cannot be null; delete the entry instead."
            )
        if entry.started_at is not None and entry.ended_at is None:
            raise _invalid(
                "duration_seconds",
                "Stop the running timer before changing its duration.",
                "timer_running",
            )
        if duration != entry.duration_seconds:
            entry.duration_seconds = duration
            changed = True
    if changed:
        entry.version += 1
    await db.commit()
    await db.refresh(entry)
    return await _entry_read(db, entry, caller=user)


async def delete_entry(
    db: AsyncSession, user: User, entry_id: int, *, version: int | None = None
) -> None:
    entry = await db.get(TimeEntry, entry_id)
    if entry is None:
        raise not_found("Time entry")
    await _authorize_entry(db, user, entry, write=True)
    await _lock_week(
        db,
        user_id=entry.user_id,
        workspace_id=entry.workspace_id,
        week_start=monday_of(entry.work_date),
    )
    locked = await db.scalar(
        select(TimeEntry)
        .where(TimeEntry.id == entry_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise not_found("Time entry")
    entry = locked
    await _authorize_entry(db, user, entry, write=True)
    if version is not None and version != entry.version:
        raise _version_conflict()
    await _ensure_week_unlocked(
        db, user_id=entry.user_id, workspace_id=entry.workspace_id, day=entry.work_date
    )
    await db.delete(entry)
    await db.commit()


async def list_task_entries(
    db: AsyncSession,
    user: User,
    task_id: int,
    *,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> Items[TimeEntryRead]:
    from app.services.tasks.core import resolve_task

    task, _project, _role = await resolve_task(db, user, task_id)
    stmt = (
        select(TimeEntry)
        .where(TimeEntry.task_id == task.id, _readable_entry_condition(user))
        .order_by(TimeEntry.work_date.desc(), TimeEntry.id.desc())
        .offset(offset)
        .limit(min(limit, MAX_LIST_LIMIT))
    )
    rows = (await db.scalars(stmt)).all()
    return Items(items=await _entry_reads(db, list(rows), caller=user))


async def task_time_summary(db: AsyncSession, user: User, task_id: int) -> TaskTimeSummaryRead:
    from app.services.tasks.core import resolve_task

    task, _project, _role = await resolve_task(db, user, task_id)
    total_seconds, entry_count = (
        await db.execute(
            select(
                func.coalesce(func.sum(TimeEntry.duration_seconds), 0),
                func.count(TimeEntry.id),
            ).where(
                TimeEntry.task_id == task.id,
                TimeEntry.duration_seconds.is_not(None),
            )
        )
    ).one()
    my_total, my_count = (
        await db.execute(
            select(
                func.coalesce(func.sum(TimeEntry.duration_seconds), 0),
                func.count(TimeEntry.id),
            ).where(
                TimeEntry.task_id == task.id,
                TimeEntry.user_id == user.id,
                TimeEntry.duration_seconds.is_not(None),
            )
        )
    ).one()
    running = bool(
        await db.scalar(
            select(TimeEntry.id).where(
                TimeEntry.task_id == task.id,
                TimeEntry.user_id == user.id,
                TimeEntry.started_at.is_not(None),
                TimeEntry.ended_at.is_(None),
            )
        )
    )
    estimate = task.estimate
    return TaskTimeSummaryRead(
        task_id=task.id,
        total_seconds=int(total_seconds or 0),
        entry_count=int(entry_count or 0),
        my_total_seconds=int(my_total or 0),
        my_entry_count=int(my_count or 0),
        running=running,
        estimate=estimate,
        estimate_seconds=None if estimate is None else int(estimate) * 3600,
    )


# --- timesheets -----------------------------------------------------------------


async def _workspace_role(db: AsyncSession, user: User, workspace_id: int) -> str:
    _workspace, role = await require_workspace_role(db, user, workspace_id, "viewer")
    return role


async def _timesheet_row(
    db: AsyncSession, *, user_id: int, workspace_id: int, week_start: date, for_update: bool = False
) -> Timesheet | None:
    stmt = select(Timesheet).where(
        Timesheet.user_id == user_id,
        Timesheet.workspace_id == workspace_id,
        Timesheet.week_start == week_start,
    )
    if for_update:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def _week_entries(
    db: AsyncSession, *, user_id: int, workspace_id: int, week_start: date
) -> list[TimeEntry]:
    return list(
        (
            await db.scalars(
                select(TimeEntry)
                .where(
                    TimeEntry.user_id == user_id,
                    TimeEntry.workspace_id == workspace_id,
                    TimeEntry.work_date >= week_start,
                    TimeEntry.work_date <= week_start + timedelta(days=6),
                    TimeEntry.project_id.in_(_live_project_select()),
                    TimeEntry.task_id.in_(_live_task_select()),
                )
                .order_by(TimeEntry.work_date, TimeEntry.id)
                .limit(MAX_WEEK_ENTRIES)
            )
        ).all()
    )


async def _timesheet_read(
    db: AsyncSession,
    *,
    caller: User,
    workspace_id: int,
    target_user_id: int,
    week_start: date,
    role: str,
    row: Timesheet | None = None,
) -> TimesheetRead:
    user_row = await db.execute(select(User.display_name).where(User.id == target_user_id))
    display_name = user_row.scalar_one_or_none()
    entries = await _week_entries(
        db, user_id=target_user_id, workspace_id=workspace_id, week_start=week_start
    )
    entry_reads = await _entry_reads(db, entries, caller=caller)
    total_seconds = sum(int(entry.duration_seconds or 0) for entry in entries)
    reviewer_name: str | None = None
    if row is not None and row.reviewed_by_id is not None:
        reviewer_name = await db.scalar(
            select(User.display_name).where(User.id == row.reviewed_by_id)
        )
    status = "draft" if row is None else str(row.status)
    is_admin = has_role(role, "admin")
    is_owner = target_user_id == caller.id
    can_submit = is_owner and status in ("draft", "rejected")
    can_withdraw = is_owner and status == "submitted"
    can_review = (not is_owner) and is_admin and status == "submitted"
    return TimesheetRead(
        workspace_id=workspace_id,
        user_id=target_user_id,
        user_display_name=None if display_name is None else str(display_name),
        week_start=week_start,
        week_end=week_start + timedelta(days=6),
        status=status,  # type: ignore[arg-type]
        version=0 if row is None else int(row.version),
        submitted_at=None if row is None else row.submitted_at,
        reviewed_by_id=None if row is None else row.reviewed_by_id,
        reviewed_by_display_name=None if reviewer_name is None else str(reviewer_name),
        reviewed_at=None if row is None else row.reviewed_at,
        review_note=None if row is None else row.review_note,
        total_seconds=total_seconds,
        entry_count=len(entries),
        entries=entry_reads,
        can_submit=can_submit,
        can_withdraw=can_withdraw,
        can_review=can_review,
        created_at=None if row is None else row.created_at,
        updated_at=None if row is None else row.updated_at,
    )


async def get_timesheet(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    target_user_id: int,
    week_start: date,
) -> TimesheetRead:
    role = await _workspace_role(db, user, workspace_id)
    _require_monday(week_start)
    if target_user_id != user.id and not has_role(role, "admin"):
        raise forbidden()
    if await db.get(User, target_user_id) is None:
        raise not_found("User")
    row = await _timesheet_row(
        db, user_id=target_user_id, workspace_id=workspace_id, week_start=week_start
    )
    return await _timesheet_read(
        db,
        caller=user,
        workspace_id=workspace_id,
        target_user_id=target_user_id,
        week_start=week_start,
        role=role,
        row=row,
    )


async def list_timesheets(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    *,
    user_id: int | None = None,
    status: str | None = None,
    from_week: date | None = None,
    to_week: date | None = None,
    limit: int = 50,
    offset: int = 0,
) -> Items[TimesheetSummaryRead]:
    role = await _workspace_role(db, user, workspace_id)
    is_admin = has_role(role, "admin")
    if user_id is not None and user_id != user.id and not is_admin:
        raise forbidden()
    if status is not None and status not in TIMESHEET_STATUSES:
        raise _invalid("status", "Use one of " + ", ".join(TIMESHEET_STATUSES) + ".")
    if from_week is not None:
        _require_monday(from_week)
    if to_week is not None:
        _require_monday(to_week)
    _validate_range(
        None if from_week is None else from_week,
        None if to_week is None else to_week,
    )
    stmt = select(Timesheet).where(Timesheet.workspace_id == workspace_id)
    if not is_admin:
        stmt = stmt.where(Timesheet.user_id == user.id)
    elif user_id is not None:
        stmt = stmt.where(Timesheet.user_id == user_id)
    if status is not None:
        stmt = stmt.where(Timesheet.status == status)
    if from_week is not None:
        stmt = stmt.where(Timesheet.week_start >= from_week)
    if to_week is not None:
        stmt = stmt.where(Timesheet.week_start <= to_week)
    rows = list(
        (
            await db.scalars(
                stmt.order_by(Timesheet.week_start.desc(), Timesheet.user_id, Timesheet.id)
                .offset(offset)
                .limit(min(limit, MAX_TIMESHEET_LIST_LIMIT))
            )
        ).all()
    )
    if not rows:
        return Items(items=[])
    row_ids = [row.id for row in rows]
    user_ids = {row.user_id for row in rows}
    reviewer_ids = {row.reviewed_by_id for row in rows if row.reviewed_by_id is not None}
    names = {
        int(uid): str(name)
        for uid, name in (
            await db.execute(
                select(User.id, User.display_name).where(User.id.in_(user_ids | reviewer_ids))
            )
        ).all()
    }
    totals = (
        await db.execute(
            select(
                Timesheet.id,
                func.coalesce(func.sum(TimeEntry.duration_seconds), 0),
                func.count(TimeEntry.id),
            )
            .outerjoin(
                TimeEntry,
                and_(
                    TimeEntry.user_id == Timesheet.user_id,
                    TimeEntry.workspace_id == Timesheet.workspace_id,
                    TimeEntry.work_date >= Timesheet.week_start,
                    TimeEntry.work_date <= Timesheet.week_start + 6,
                    TimeEntry.project_id.in_(_live_project_select()),
                    TimeEntry.task_id.in_(_live_task_select()),
                ),
            )
            .where(Timesheet.id.in_(row_ids))
            .group_by(Timesheet.id)
        )
    ).all()
    totals_by_id = {
        int(ts_id): (int(seconds or 0), int(count or 0)) for ts_id, seconds, count in totals
    }
    items: list[TimesheetSummaryRead] = []
    for row in rows:
        seconds, count = totals_by_id.get(row.id, (0, 0))
        items.append(
            TimesheetSummaryRead(
                id=row.id,
                workspace_id=row.workspace_id,
                user_id=row.user_id,
                user_display_name=names.get(row.user_id),
                week_start=row.week_start,
                week_end=row.week_start + timedelta(days=6),
                status=row.status,  # type: ignore[arg-type]
                version=row.version,
                total_seconds=seconds,
                entry_count=count,
                submitted_at=row.submitted_at,
                reviewed_by_id=row.reviewed_by_id,
                reviewed_by_display_name=(
                    None if row.reviewed_by_id is None else names.get(row.reviewed_by_id)
                ),
                reviewed_at=row.reviewed_at,
                review_note=row.review_note,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
        )
    return Items(items=items)


async def submit_timesheet(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    target_user_id: int,
    week_start: date,
    payload: TimesheetAction,
) -> TimesheetRead:
    role = await _workspace_role(db, user, workspace_id)
    _require_monday(week_start)
    if target_user_id != user.id:
        raise forbidden()
    await _lock_week(db, user_id=user.id, workspace_id=workspace_id, week_start=week_start)
    entries = await _week_entries(
        db, user_id=user.id, workspace_id=workspace_id, week_start=week_start
    )
    if not entries:
        raise validation_error(
            "timesheet_empty",
            "This week has no time entries to submit.",
            "week_start",
            "Log time before submitting the week.",
        )
    if any(entry.started_at is not None and entry.ended_at is None for entry in entries):
        raise conflict("timesheet_running_timer", "Stop the running timer before submitting.")
    row = await _timesheet_row(
        db,
        user_id=user.id,
        workspace_id=workspace_id,
        week_start=week_start,
        for_update=True,
    )
    now = _now()
    if row is None:
        row = Timesheet(
            workspace_id=workspace_id,
            user_id=user.id,
            week_start=week_start,
            status="submitted",
            submitted_at=now,
            version=1,
        )
        db.add(row)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            raise conflict(
                "timesheet_already_submitted", "This timesheet is already submitted."
            ) from None
    else:
        if row.status == "submitted":
            raise conflict("timesheet_already_submitted", "This timesheet is already submitted.")
        if row.status == "approved":
            raise conflict("timesheet_approved", "This timesheet is approved and locked.")
        if payload.version is None or payload.version != row.version:
            raise _version_conflict(
                f"Timesheet version conflict: current version is {row.version}."
            )
        row.status = "submitted"
        row.submitted_at = now
        row.reviewed_by_id = None
        row.reviewed_at = None
        row.review_note = None
        row.version += 1
    await db.commit()
    await db.refresh(row)
    return await _timesheet_read(
        db,
        caller=user,
        workspace_id=workspace_id,
        target_user_id=user.id,
        week_start=week_start,
        role=role,
        row=row,
    )


async def withdraw_timesheet(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    target_user_id: int,
    week_start: date,
    payload: TimesheetAction,
) -> TimesheetRead:
    role = await _workspace_role(db, user, workspace_id)
    _require_monday(week_start)
    if target_user_id != user.id:
        raise forbidden()
    await _lock_week(db, user_id=user.id, workspace_id=workspace_id, week_start=week_start)
    row = await _timesheet_row(
        db,
        user_id=user.id,
        workspace_id=workspace_id,
        week_start=week_start,
        for_update=True,
    )
    if row is None or row.status != "submitted":
        raise conflict("timesheet_state", "Only a submitted timesheet can be withdrawn.")
    if payload.version is None or payload.version != row.version:
        raise _version_conflict(f"Timesheet version conflict: current version is {row.version}.")
    row.status = "draft"
    row.submitted_at = None
    row.reviewed_by_id = None
    row.reviewed_at = None
    row.review_note = None
    row.version += 1
    await db.commit()
    await db.refresh(row)
    return await _timesheet_read(
        db,
        caller=user,
        workspace_id=workspace_id,
        target_user_id=user.id,
        week_start=week_start,
        role=role,
        row=row,
    )


async def _review_timesheet(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    target_user_id: int,
    week_start: date,
    payload: TimesheetReview,
    *,
    approve: bool,
) -> TimesheetRead:
    role = await _workspace_role(db, user, workspace_id)
    if not has_role(role, "admin"):
        raise forbidden()
    _require_monday(week_start)
    if target_user_id == user.id:
        raise AppError("forbidden", "You cannot review your own timesheet.", 403)
    await _lock_week(db, user_id=target_user_id, workspace_id=workspace_id, week_start=week_start)
    row = await _timesheet_row(
        db,
        user_id=target_user_id,
        workspace_id=workspace_id,
        week_start=week_start,
        for_update=True,
    )
    if row is None or row.status != "submitted":
        raise conflict("timesheet_state", "Only a submitted timesheet can be reviewed.")
    if payload.version != row.version:
        raise _version_conflict(f"Timesheet version conflict: current version is {row.version}.")
    row.status = "approved" if approve else "rejected"
    row.reviewed_by_id = user.id
    row.reviewed_at = _now()
    row.review_note = payload.note
    row.version += 1
    await db.commit()
    await db.refresh(row)
    return await _timesheet_read(
        db,
        caller=user,
        workspace_id=workspace_id,
        target_user_id=target_user_id,
        week_start=week_start,
        role=role,
        row=row,
    )


async def approve_timesheet(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    target_user_id: int,
    week_start: date,
    payload: TimesheetReview,
) -> TimesheetRead:
    return await _review_timesheet(
        db, user, workspace_id, target_user_id, week_start, payload, approve=True
    )


async def reject_timesheet(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    target_user_id: int,
    week_start: date,
    payload: TimesheetReview,
) -> TimesheetRead:
    return await _review_timesheet(
        db, user, workspace_id, target_user_id, week_start, payload, approve=False
    )


# --- CSV export -----------------------------------------------------------------


def _csv_cell(value: str) -> str:
    """Neutralise spreadsheet formula injection in one CSV cell."""
    stripped = value.lstrip(" \t\r\n")
    if stripped and stripped[0] in "=+-@|%":
        return "'" + value
    return value


def _csv(rows: Sequence[Sequence[object]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for row in rows:
        writer.writerow([_csv_cell("" if value is None else str(value)) for value in row])
    return buffer.getvalue()


async def timesheet_csv(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    target_user_id: int,
    week_start: date,
) -> tuple[str, str]:
    """Return (filename, body) for one user's weekly timesheet CSV."""
    sheet = await get_timesheet(db, user, workspace_id, target_user_id, week_start)
    rows: list[Sequence[object]] = [
        (
            "work_date",
            "user",
            "task_key",
            "task_title",
            "duration_seconds",
            "hours",
            "description",
            "billable",
            "status",
        )
    ]
    for entry in sheet.entries:
        seconds = entry.duration_seconds
        rows.append(
            (
                entry.work_date.isoformat(),
                entry.user_display_name or str(entry.user_id),
                entry.task_key or str(entry.task_id),
                entry.task_title or "",
                "" if seconds is None else seconds,
                "" if seconds is None else f"{seconds / 3600:.2f}",
                entry.description or "",
                "true" if entry.billable else "false",
                "running" if entry.is_running else "completed",
            )
        )
    rows.append(())
    rows.append(("total_seconds", sheet.total_seconds))
    filename = f"timesheet-{workspace_id}-{target_user_id}-{week_start.isoformat()}.csv"
    return filename, _csv(rows)


async def project_time_csv(
    db: AsyncSession,
    user: User,
    project_id: int,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    user_id: int | None = None,
) -> tuple[str, str]:
    """CSV of the entries the caller may read in one visible project."""
    project, _role = await require_project_role(db, user, project_id, "viewer")
    _validate_range(date_from, date_to)
    stmt = select(TimeEntry).where(
        TimeEntry.project_id == project.id,
        _readable_entry_condition(user),
    )
    if date_from is not None:
        stmt = stmt.where(TimeEntry.work_date >= date_from)
    if date_to is not None:
        stmt = stmt.where(TimeEntry.work_date <= date_to)
    if user_id is not None:
        stmt = stmt.where(TimeEntry.user_id == user_id)
    stmt = stmt.order_by(TimeEntry.work_date, TimeEntry.id)
    count = await db.scalar(select(func.count()).select_from(stmt.subquery()))
    if int(count or 0) > MAX_EXPORT_ROWS:
        raise _invalid(
            "date_to",
            f"Export exceeds {MAX_EXPORT_ROWS} entries; narrow the date range or filters.",
        )
    entries = list((await db.scalars(stmt.limit(MAX_EXPORT_ROWS))).all())
    reads = await _entry_reads(db, entries, caller=user)
    rows: list[Sequence[object]] = [
        (
            "work_date",
            "user",
            "task_key",
            "task_title",
            "duration_seconds",
            "hours",
            "description",
            "billable",
            "status",
            "started_at",
            "ended_at",
        )
    ]
    for entry in reads:
        seconds = entry.duration_seconds
        rows.append(
            (
                entry.work_date.isoformat(),
                entry.user_display_name or str(entry.user_id),
                entry.task_key or str(entry.task_id),
                entry.task_title or "",
                "" if seconds is None else seconds,
                "" if seconds is None else f"{seconds / 3600:.2f}",
                entry.description or "",
                "true" if entry.billable else "false",
                "running" if entry.is_running else "completed",
                "" if entry.started_at is None else entry.started_at.isoformat(),
                "" if entry.ended_at is None else entry.ended_at.isoformat(),
            )
        )
    filename = f"project-{project.key_prefix.lower()}-time.csv"
    return filename, _csv(rows)

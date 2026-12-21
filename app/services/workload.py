"""Workload & capacity planning service (E20).

A workload report groups open tasks with due dates in a bounded date range
into calendar week or month buckets and credits each assignee their estimate
raw integer (the workspace's points/hours unit). A multi-assignee task is
credited once per person, matching the dashboard workload widget; unassigned
tasks form one separate row when requested.

Geometry and visible scope follow the same project-private model as
dashboards: every task query embeds a visibility-scoped project subquery, so
an invisible project is never counted and a project filter can only narrow
the caller-visible set. Capacity settings are workspace-scoped; only
workspace admins may edit settings or per-user overrides, while any workspace
or project viewer may read workload data.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from app.errors import conflict, not_found, validation_error
from app.models import (
    Project,
    ProjectMember,
    Task,
    TaskAssignee,
    TaskStatus,
    User,
    WorkloadCapacity,
    WorkloadSetting,
    Workspace,
    WorkspaceMember,
    utcnow,
)
from app.schemas.common import Items
from app.schemas.workload import (
    DEFAULT_WEEKLY_CAPACITY,
    MAX_WORKLOAD_ASSIGNEES,
    MAX_WORKLOAD_BUCKETS,
    MAX_WORKLOAD_FILTER_IDS,
    MAX_WORKLOAD_FILTER_PROJECTS,
    MAX_WORKLOAD_RANGE_DAYS,
    MAX_WORKLOAD_TASKS,
    MAX_WORKLOAD_TASKS_PER_BUCKET,
    WorkloadBucketRead,
    WorkloadCapacityPut,
    WorkloadCapacityRead,
    WorkloadFilters,
    WorkloadRead,
    WorkloadRowRead,
    WorkloadSettingPatch,
    WorkloadSettingRead,
    WorkloadTaskRead,
)
from app.services.authz import (
    has_role,
    require_project_role,
    require_workspace_role,
    visible_project_ids,
    workspace_role_for,
)
from app.vocabularies import (
    WORKLOAD_GRANULARITIES,
    TaskPriority,
    WorkloadEstimateUnit,
    WorkloadGranularity,
)


@dataclass
class _Acc:
    """Running totals and bounded task rows for one assignee and bucket."""

    estimate_total: int = 0
    open_tasks: int = 0
    overdue_tasks: int = 0
    tasks_total: int = 0
    tasks: list[WorkloadTaskRead] = dataclass_field(default_factory=list)


# --- validation and range helpers ---------------------------------------------


def _invalid(field: str, detail: str) -> Exception:
    return validation_error("validation_error", "Request validation failed.", field, detail)


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError:
        raise _invalid("timezone", "Use an IANA timezone name, e.g. Europe/Berlin.") from None


def _unique_ids(field: str, values: list[int], maximum: int) -> list[int]:
    seen: set[int] = set()
    result: list[int] = []
    for value in values:
        if value < 1:
            raise _invalid(field, "Ids must be positive integers.")
        if value not in seen:
            seen.add(value)
            result.append(value)
    if len(result) > maximum:
        raise _invalid(field, f"At most {maximum} ids.")
    return result


def normalize_workload_filters(raw: WorkloadFilters) -> WorkloadFilters:
    """Validate and normalise query filters (422 on any violation)."""
    _zone(raw.timezone)
    project_ids = _unique_ids("project_ids", raw.project_ids, MAX_WORKLOAD_FILTER_PROJECTS)
    status_ids = _unique_ids("status_ids", raw.status_ids, MAX_WORKLOAD_FILTER_IDS)
    assignee_ids = _unique_ids("assignee_ids", raw.assignee_ids, MAX_WORKLOAD_FILTER_IDS)
    priority = list(dict.fromkeys(raw.priority))
    return WorkloadFilters(
        project_ids=project_ids,
        status_ids=status_ids,
        assignee_ids=assignee_ids,
        priority=priority,
        include_subtasks=raw.include_subtasks,
        include_unassigned=raw.include_unassigned,
        timezone=raw.timezone,
    )


def _last_day_of_month(day: date) -> date:
    if day.month == 12:
        return date(day.year, 12, 31)
    return date(day.year, day.month + 1, 1) - timedelta(days=1)


def _natural_bucket_start(day: date, granularity: WorkloadGranularity) -> date:
    if granularity == "week":
        return day - timedelta(days=day.weekday())
    return day.replace(day=1)


def _natural_bucket_end(day: date, granularity: WorkloadGranularity) -> date:
    if granularity == "week":
        return day + timedelta(days=6 - day.weekday())
    return _last_day_of_month(day)


def _reject_out_of_bounds(field: str, day: date) -> None:
    # Keep enough headroom for bucket boundary arithmetic before date.max.
    if day > date.max - timedelta(days=MAX_WORKLOAD_RANGE_DAYS + 31):
        raise _invalid(field, "Date is out of bounds.")


def _resolve_range(
    raw_from: date | None,
    raw_to: date | None,
    granularity: WorkloadGranularity,
    zone: ZoneInfo,
) -> tuple[date, date]:
    if raw_from is not None:
        _reject_out_of_bounds("date_from", raw_from)
    if raw_to is not None:
        _reject_out_of_bounds("date_to", raw_to)
    today = datetime.now(zone).date()
    if raw_from is None and raw_to is None:
        start = _natural_bucket_start(today, granularity)
        end = _natural_bucket_end(today, granularity)
    elif raw_to is None:
        assert raw_from is not None
        start = raw_from
        end = _natural_bucket_end(start, granularity)
    elif raw_from is None:
        end = raw_to
        start = _natural_bucket_start(end, granularity)
    else:
        start, end = raw_from, raw_to
        if start > end:
            raise _invalid("date_to", "date_to must not be before date_from.")
    days = (end - start).days + 1
    if days > MAX_WORKLOAD_RANGE_DAYS:
        raise _invalid("date_to", f"Use a range of at most {MAX_WORKLOAD_RANGE_DAYS} days.")
    return start, end


def _date_buckets(
    start: date, end: date, granularity: WorkloadGranularity
) -> list[tuple[date, date]]:
    """Calendar bucket segments covering start..end, clipped at the range edges."""
    buckets: list[tuple[date, date]] = []
    cursor = _natural_bucket_start(start, granularity)
    while cursor <= end:
        natural_end = _natural_bucket_end(cursor, granularity)
        buckets.append((max(cursor, start), min(natural_end, end)))
        if natural_end >= end:
            break
        cursor = natural_end + timedelta(days=1)
    if len(buckets) > MAX_WORKLOAD_BUCKETS:
        raise _invalid("date_to", "Date range produces too many buckets.")
    return buckets


def _prorated_capacity(weekly_capacity: int, start: date, end: date) -> int:
    """Weekly capacity prorated by the days covered by one bucket (min 1)."""
    days = (end - start).days + 1
    return max(1, round(weekly_capacity * days / 7))


def _setting_values(row: WorkloadSetting | None) -> tuple[WorkloadEstimateUnit, int, int]:
    if row is None:
        return cast(WorkloadEstimateUnit, "points"), DEFAULT_WEEKLY_CAPACITY, 1
    return (
        cast(WorkloadEstimateUnit, row.estimate_unit),
        int(row.default_weekly_capacity),
        int(row.version),
    )


def _setting_read(row: WorkloadSetting | None, workspace: Workspace) -> WorkloadSettingRead:
    unit, capacity, version = _setting_values(row)
    return WorkloadSettingRead(
        workspace_id=workspace.id,
        estimate_unit=unit,
        default_weekly_capacity=capacity,
        version=version,
        # No row means "never saved": there is no honest timestamp to report.
        # A workspace timestamp would make an unrelated rename look like a
        # workload edit and trip the MCP expected_updated_at precondition.
        updated_at=None if row is None else row.updated_at,
    )


def _conflict_detail(resource: str, current_version: int | None) -> str:
    message = f"{resource} changed on the server; reload and retry"
    if current_version is not None:
        message += f" (current version {current_version})"
    return message + "."


def _capacity_read(
    *,
    workspace_id: int,
    user_id: int,
    username: str,
    display_name: str,
    default_capacity: int,
    override: WorkloadCapacity | None,
) -> WorkloadCapacityRead:
    return WorkloadCapacityRead(
        workspace_id=workspace_id,
        user_id=user_id,
        username=username,
        display_name=display_name,
        weekly_capacity=(
            int(override.weekly_capacity) if override is not None else default_capacity
        ),
        override_weekly_capacity=(int(override.weekly_capacity) if override is not None else None),
        is_override=override is not None,
        version=int(override.version) if override is not None else None,
        updated_at=override.updated_at if override is not None else None,
    )


# --- settings and capacities ---------------------------------------------------


async def get_workload_settings(
    db: AsyncSession, user: User, workspace_id: int
) -> WorkloadSettingRead:
    """Read workspace workload settings (defaults when no row exists yet)."""
    workspace, _role = await require_workspace_role(db, user, workspace_id, "viewer")
    row = await db.get(WorkloadSetting, workspace_id)
    return _setting_read(row, workspace)


async def _fresh_setting(db: AsyncSession, workspace_id: int) -> WorkloadSetting | None:
    """Re-read the setting past the identity map (another transaction may win)."""
    return await db.scalar(
        select(WorkloadSetting)
        .where(WorkloadSetting.workspace_id == workspace_id)
        .execution_options(populate_existing=True)
    )


async def _fresh_capacity(
    db: AsyncSession, workspace_id: int, user_id: int
) -> WorkloadCapacity | None:
    return await db.scalar(
        select(WorkloadCapacity)
        .where(
            WorkloadCapacity.workspace_id == workspace_id,
            WorkloadCapacity.user_id == user_id,
        )
        .execution_options(populate_existing=True)
    )


async def update_workload_settings(
    db: AsyncSession, user: User, workspace_id: int, payload: WorkloadSettingPatch
) -> WorkloadSettingRead:
    """Update estimate unit/default capacity; a stale version is a 409.

    The write is one atomic ``INSERT ... ON CONFLICT DO UPDATE`` guarded by a
    version predicate. ``SELECT ... FOR UPDATE`` cannot serialize the FIRST
    write (a missing row locks nothing), so two concurrent first writes used
    to race into a duplicate-key IntegrityError (a 500). With the upsert the
    winner inserts and the loser's conflict branch fails its predicate: one
    success and one documented 409, never a 500 and never a lost update.
    """
    workspace, _role = await require_workspace_role(db, user, workspace_id, "admin")
    row = await _fresh_setting(db, workspace_id)
    current_unit, current_capacity, current_version = _setting_values(row)
    if payload.version is not None and payload.version != current_version:
        raise conflict("version_conflict", _conflict_detail("Workload settings", current_version))
    new_unit = payload.estimate_unit if payload.estimate_unit is not None else current_unit
    new_capacity = (
        payload.default_weekly_capacity
        if payload.default_weekly_capacity is not None
        else current_capacity
    )
    if new_unit != current_unit or new_capacity != current_capacity:
        written = await db.scalar(
            pg_insert(WorkloadSetting)
            .values(
                workspace_id=workspace_id,
                estimate_unit=new_unit,
                default_weekly_capacity=new_capacity,
                version=current_version + 1,
            )
            .on_conflict_do_update(
                index_elements=[WorkloadSetting.workspace_id],
                set_={
                    "estimate_unit": new_unit,
                    "default_weekly_capacity": new_capacity,
                    "version": WorkloadSetting.version + 1,
                    "updated_at": func.now(),
                },
                where=WorkloadSetting.version == current_version,
            )
            .returning(WorkloadSetting.version)
        )
        if written is None:
            latest = await db.scalar(
                select(WorkloadSetting.version).where(WorkloadSetting.workspace_id == workspace_id)
            )
            raise conflict(
                "version_conflict",
                _conflict_detail("Workload settings", None if latest is None else int(latest)),
            )
        await db.commit()
    return _setting_read(await _fresh_setting(db, workspace_id), workspace)


async def list_workload_capacities(
    db: AsyncSession, user: User, workspace_id: int
) -> Items[WorkloadCapacityRead]:
    """Every active workspace member with effective capacity and overrides."""
    await require_workspace_role(db, user, workspace_id, "viewer")
    setting = await db.get(WorkloadSetting, workspace_id)
    _unit, default_capacity, _version = _setting_values(setting)
    rows = (
        await db.execute(
            select(WorkspaceMember.user_id, User.username, User.display_name)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                User.is_disabled.is_(False),
            )
            .order_by(User.display_name, User.id)
        )
    ).all()
    overrides = {
        int(row.user_id): row
        for row in (
            await db.scalars(
                select(WorkloadCapacity).where(WorkloadCapacity.workspace_id == workspace_id)
            )
        ).all()
    }
    return Items(
        items=[
            _capacity_read(
                workspace_id=workspace_id,
                user_id=int(member_user_id),
                username=str(username),
                display_name=str(display_name),
                default_capacity=default_capacity,
                override=overrides.get(int(member_user_id)),
            )
            for member_user_id, username, display_name in rows
        ]
    )


async def set_workload_capacity(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    target_user_id: int,
    payload: WorkloadCapacityPut,
) -> WorkloadCapacityRead:
    """Create or update one user's weekly capacity override."""
    await require_workspace_role(db, user, workspace_id, "admin")
    target = (
        await db.execute(
            select(WorkspaceMember.user_id, User.username, User.display_name)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == target_user_id,
            )
        )
    ).one_or_none()
    if target is None:
        raise _invalid("user_id", "That user is not a workspace member.")
    _member_id, username, display_name = target
    row = await _fresh_capacity(db, workspace_id, target_user_id)
    if row is None:
        if payload.version is not None:
            raise conflict(
                "version_conflict", "This user has no capacity override; omit version to set one."
            )
    elif payload.version is not None and payload.version != row.version:
        raise conflict("version_conflict", _conflict_detail("Capacity", int(row.version)))
    if row is None or row.weekly_capacity != payload.weekly_capacity:
        # Atomic upsert, like the settings: a missing row cannot be locked, so
        # two concurrent first writes must serialize in the database. Create
        # uses DO NOTHING (a concurrent creator wins and this call is a 409);
        # update uses DO UPDATE guarded by the observed version (no lost
        # update). Either way there is no IntegrityError -> 500 path.
        statement = pg_insert(WorkloadCapacity).values(
            workspace_id=workspace_id,
            user_id=target_user_id,
            weekly_capacity=payload.weekly_capacity,
            version=1 if row is None else int(row.version) + 1,
        )
        if row is None:
            statement = statement.on_conflict_do_nothing(
                index_elements=[WorkloadCapacity.workspace_id, WorkloadCapacity.user_id]
            )
        else:
            statement = statement.on_conflict_do_update(
                index_elements=[WorkloadCapacity.workspace_id, WorkloadCapacity.user_id],
                set_={
                    "weekly_capacity": payload.weekly_capacity,
                    "version": WorkloadCapacity.version + 1,
                    "updated_at": func.now(),
                },
                where=WorkloadCapacity.version == int(row.version),
            )
        written = await db.scalar(statement.returning(WorkloadCapacity.version))
        if written is None:
            latest = await db.scalar(
                select(WorkloadCapacity.version).where(
                    WorkloadCapacity.workspace_id == workspace_id,
                    WorkloadCapacity.user_id == target_user_id,
                )
            )
            raise conflict(
                "version_conflict",
                _conflict_detail("Capacity", None if latest is None else int(latest)),
            )
        await db.commit()
        row = await _fresh_capacity(db, workspace_id, target_user_id)
    setting = await db.get(WorkloadSetting, workspace_id)
    _unit, default_capacity, _version = _setting_values(setting)
    return _capacity_read(
        workspace_id=workspace_id,
        user_id=target_user_id,
        username=str(username),
        display_name=str(display_name),
        default_capacity=default_capacity,
        override=row,
    )


async def clear_workload_capacity(
    db: AsyncSession, user: User, workspace_id: int, target_user_id: int, version: int | None
) -> None:
    """Remove a capacity override (idempotent when no override exists)."""
    await require_workspace_role(db, user, workspace_id, "admin")
    member = await db.scalar(
        select(WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == target_user_id,
        )
    )
    if member is None:
        raise _invalid("user_id", "That user is not a workspace member.")
    row = await db.scalar(
        select(WorkloadCapacity)
        .where(
            WorkloadCapacity.workspace_id == workspace_id,
            WorkloadCapacity.user_id == target_user_id,
        )
        .with_for_update()
    )
    if row is None:
        return
    if version is not None and version != row.version:
        raise conflict("version_conflict", "Capacity changed on the server; reload and retry.")
    await db.execute(
        delete(WorkloadCapacity).where(
            WorkloadCapacity.workspace_id == workspace_id,
            WorkloadCapacity.user_id == target_user_id,
        )
    )
    await db.commit()


# --- workload report -----------------------------------------------------------


async def _member_pool(
    db: AsyncSession, *, workspace_id: int, project_id: int | None
) -> dict[int, str]:
    if project_id is not None:
        rows = (
            await db.execute(
                select(User.id, User.display_name)
                .join(ProjectMember, ProjectMember.user_id == User.id)
                .where(
                    ProjectMember.project_id == project_id,
                    User.is_disabled.is_(False),
                )
            )
        ).all()
    else:
        rows = (
            await db.execute(
                select(User.id, User.display_name)
                .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                .where(
                    WorkspaceMember.workspace_id == workspace_id,
                    User.is_disabled.is_(False),
                )
            )
        ).all()
    return {int(user_id): str(display_name) for user_id, display_name in rows}


async def _build_workload(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: int,
    project_id: int | None,
    echo_project_ids: list[int],
    scope_select: Select[int],
    filters: WorkloadFilters,
    granularity: WorkloadGranularity,
    date_from: date | None,
    date_to: date | None,
    setting: WorkloadSetting | None,
    can_manage: bool,
) -> WorkloadRead:
    zone = _zone(filters.timezone)
    start, end = _resolve_range(date_from, date_to, granularity, zone)
    buckets = _date_buckets(start, end, granularity)
    today = datetime.now(zone).date()
    estimate_unit, default_capacity, _version = _setting_values(setting)

    names = await _member_pool(db, workspace_id=workspace_id, project_id=project_id)
    allowed_assignees = set(filters.assignee_ids) if filters.assignee_ids else None

    overrides = {
        int(row.user_id): row
        for row in (
            await db.scalars(
                select(WorkloadCapacity).where(WorkloadCapacity.workspace_id == workspace_id)
            )
        ).all()
    }
    pool_ids = set(names)
    if allowed_assignees is not None:
        pool_ids &= allowed_assignees

    by_user: dict[int, list[_Acc]] = {uid: [_Acc() for _ in buckets] for uid in pool_ids}
    unassigned_acc = [_Acc() for _ in buckets]

    def bucket_index(day: date) -> int:
        for index, (bucket_start, bucket_end) in enumerate(buckets):
            if bucket_start <= day <= bucket_end:
                return index
        return -1

    def credit(acc: _Acc, task: WorkloadTaskRead, estimate: int, overdue: bool) -> None:
        acc.estimate_total += estimate
        acc.open_tasks += 1
        acc.tasks_total += 1
        if overdue:
            acc.overdue_tasks += 1
        if len(acc.tasks) < MAX_WORKLOAD_TASKS_PER_BUCKET:
            acc.tasks.append(task)

    # One streamed statement joins the assignee rows, so nothing is
    # materialised for the whole range and no task-id IN list can approach
    # PostgreSQL's bind-parameter limit. Memory is O(assignees x buckets +
    # capped task lists), not O(tasks).
    stmt = (
        select(
            Task.id,
            Task.task_number,
            Task.title,
            Task.project_id,
            Project.name,
            Project.key_prefix,
            Task.status_id,
            TaskStatus.name,
            Task.priority,
            Task.due_date,
            Task.estimate,
            Task.version,
            TaskAssignee.user_id,
            User.display_name,
        )
        .join(Project, Project.id == Task.project_id)
        .join(TaskStatus, TaskStatus.id == Task.status_id)
        .outerjoin(TaskAssignee, TaskAssignee.task_id == Task.id)
        .outerjoin(User, User.id == TaskAssignee.user_id)
        .where(
            Task.deleted_at.is_(None),
            Task.completed_at.is_(None),
            Task.due_date.is_not(None),
            Task.due_date >= start,
            Task.due_date <= end,
            Task.workspace_id == workspace_id,
            Task.project_id.in_(scope_select),
        )
    )
    if not filters.include_subtasks:
        stmt = stmt.where(Task.parent_task_id.is_(None))
    if filters.status_ids:
        stmt = stmt.where(Task.status_id.in_(filters.status_ids))
    if filters.priority:
        stmt = stmt.where(Task.priority.in_(filters.priority))
    if filters.assignee_ids:
        matching_assignee = select(TaskAssignee.task_id).where(
            TaskAssignee.user_id.in_(filters.assignee_ids)
        )
        stmt = stmt.where(Task.id.in_(matching_assignee))
    stmt = stmt.order_by(Task.due_date, Task.id, TaskAssignee.is_primary.desc(), User.id)

    streamed = await db.stream(stmt)
    async for (
        task_id,
        task_number,
        title,
        task_project_id,
        project_name,
        key_prefix,
        status_id,
        status_name,
        priority,
        due_date,
        estimate,
        version,
        assignee_user_id,
        assignee_name,
    ) in streamed:
        if due_date is None:
            continue
        index = bucket_index(due_date)
        if index < 0:
            continue
        estimate_value = int(estimate) if estimate is not None else 0
        overdue = due_date < today
        task = WorkloadTaskRead(
            id=int(task_id),
            key=f"{key_prefix}-{task_number}",
            title=str(title),
            project_id=int(task_project_id),
            project_name=str(project_name),
            status_id=int(status_id),
            status_name=str(status_name),
            priority=cast(TaskPriority, priority),
            due_date=due_date,
            estimate=None if estimate is None else estimate_value,
            version=int(version),
            # The join yields one row per assignee; the full set is filled
            # in once the payload is bounded (_fill_assignee_ids).
            assignee_ids=[int(assignee_user_id)] if assignee_user_id is not None else [],
        )
        if assignee_user_id is not None:
            uid = int(assignee_user_id)
            if allowed_assignees is not None and uid not in allowed_assignees:
                continue
            if uid not in by_user:
                by_user[uid] = [_Acc() for _ in buckets]
                names.setdefault(uid, str(assignee_name))
            credit(by_user[uid][index], task, estimate_value, overdue)
        elif filters.include_unassigned and allowed_assignees is None:
            credit(unassigned_acc[index], task, estimate_value, overdue)
    await streamed.close()

    def make_buckets(
        weekly_capacity: int | None, accs: list[_Acc]
    ) -> tuple[list[WorkloadBucketRead], int, int, int, int]:
        bucket_reads: list[WorkloadBucketRead] = []
        capacity_total = 0
        estimate_total = 0
        open_total = 0
        overdue_total = 0
        for (bucket_start, bucket_end), acc in zip(buckets, accs, strict=True):
            capacity = (
                _prorated_capacity(weekly_capacity, bucket_start, bucket_end)
                if weekly_capacity is not None
                else 0
            )
            capacity_total += capacity
            estimate_total += acc.estimate_total
            open_total += acc.open_tasks
            overdue_total += acc.overdue_tasks
            over = weekly_capacity is not None and acc.estimate_total > capacity
            bucket_reads.append(
                WorkloadBucketRead(
                    start=bucket_start,
                    end=bucket_end,
                    capacity=capacity,
                    estimate_total=acc.estimate_total,
                    open_tasks=acc.open_tasks,
                    overdue_tasks=acc.overdue_tasks,
                    over_capacity=over,
                    tasks=list(acc.tasks),
                    tasks_total=acc.tasks_total,
                    tasks_truncated=acc.tasks_total > len(acc.tasks),
                )
            )
        return bucket_reads, capacity_total, estimate_total, open_total, overdue_total

    assigned_rows: list[WorkloadRowRead] = []
    for uid in sorted(by_user):
        override = overrides.get(uid)
        weekly_capacity = (
            int(override.weekly_capacity) if override is not None else default_capacity
        )
        bucket_reads, cap_total, est_total, open_total, overdue_total = make_buckets(
            weekly_capacity, by_user.get(uid) or [_Acc() for _ in buckets]
        )
        assigned_rows.append(
            WorkloadRowRead(
                user_id=uid,
                display_name=names.get(uid, f"User {uid}"),
                weekly_capacity=weekly_capacity,
                capacity_total=cap_total,
                estimate_total=est_total,
                open_tasks=open_total,
                overdue_tasks=overdue_total,
                # Derived from the buckets so the row badge can never
                # contradict a red bucket (per-bucket rounding makes the
                # summed comparison differ at the edges).
                over_capacity=any(bucket.over_capacity for bucket in bucket_reads),
                is_override=override is not None,
                buckets=bucket_reads,
            )
        )
    assigned_rows.sort(
        key=lambda row: (
            not row.over_capacity,
            -row.estimate_total,
            -row.open_tasks,
            row.display_name.casefold(),
            row.user_id or 0,
        )
    )
    rows_truncated = len(assigned_rows) > MAX_WORKLOAD_ASSIGNEES
    # Totals cover every assigned row before the response row cap.
    total_estimate = sum(row.estimate_total for row in assigned_rows)
    total_open = sum(row.open_tasks for row in assigned_rows)
    rows = assigned_rows[:MAX_WORKLOAD_ASSIGNEES]

    unassigned_row: WorkloadRowRead | None = None
    if (
        filters.include_unassigned
        and allowed_assignees is None
        and any(acc.tasks_total > 0 for acc in unassigned_acc)
    ):
        bucket_reads, cap_total, est_total, open_total, overdue_total = make_buckets(
            None, unassigned_acc
        )
        unassigned_row = WorkloadRowRead(
            user_id=None,
            display_name="Unassigned",
            weekly_capacity=None,
            capacity_total=cap_total,
            estimate_total=est_total,
            open_tasks=open_total,
            overdue_tasks=overdue_total,
            over_capacity=False,
            is_override=False,
            buckets=bucket_reads,
        )
    if unassigned_row is not None:
        total_estimate += unassigned_row.estimate_total
        total_open += unassigned_row.open_tasks
        rows.append(unassigned_row)

    _apply_task_budget(rows)
    await _fill_assignee_ids(db, rows)

    return WorkloadRead(
        scope="project" if project_id is not None else "workspace",
        workspace_id=workspace_id,
        project_id=project_id,
        granularity=granularity,
        date_from=start,
        date_to=end,
        estimate_unit=estimate_unit,
        default_weekly_capacity=default_capacity,
        can_manage=can_manage,
        filters=WorkloadFilters(
            project_ids=echo_project_ids,
            status_ids=filters.status_ids,
            assignee_ids=filters.assignee_ids,
            priority=filters.priority,
            include_subtasks=filters.include_subtasks,
            include_unassigned=filters.include_unassigned,
            timezone=filters.timezone,
        ),
        rows=rows,
        rows_truncated=rows_truncated,
        estimate_total=total_estimate,
        open_tasks=total_open,
        generated_at=utcnow(),
    )


def _apply_task_budget(rows: list[WorkloadRowRead]) -> None:
    """Cap the returned task entries across the whole payload.

    Per-bucket caps alone still allow rows x buckets x per-bucket entries;
    one global budget keeps the response bounded no matter how many people
    or calendar buckets a report spans. Totals (`tasks_total`, estimates,
    counts) stay exact; `tasks_truncated` says a bucket's list was cut.
    """
    remaining = MAX_WORKLOAD_TASKS
    for row in rows:
        for bucket in row.buckets:
            kept = bucket.tasks[: max(remaining, 0)]
            bucket.tasks = kept
            bucket.tasks_truncated = bucket.tasks_total > len(kept)
            remaining -= len(kept)


async def _fill_assignee_ids(db: AsyncSession, rows: list[WorkloadRowRead]) -> None:
    """Fill each returned task's full assignee set with one bounded query.

    The streamed scan yields one row per assignee, so a task's own entries
    know only the person they were credited to. The returned entries are
    capped (MAX_WORKLOAD_TASKS), so this IN list is bounded too.
    """
    entries = [task for row in rows for bucket in row.buckets for task in bucket.tasks]
    if not entries:
        return
    task_ids = sorted({task.id for task in entries})
    pairs = await db.execute(
        select(TaskAssignee.task_id, TaskAssignee.user_id)
        .where(TaskAssignee.task_id.in_(task_ids))
        .order_by(TaskAssignee.task_id, TaskAssignee.is_primary.desc(), TaskAssignee.user_id)
    )
    assignees: dict[int, list[int]] = {}
    for task_id, user_id in pairs.all():
        assignees.setdefault(int(task_id), []).append(int(user_id))
    # One task can appear in several assignees' buckets as separate objects:
    # every entry gets the full set, not just the last one seen.
    for entry in entries:
        entry.assignee_ids = assignees.get(entry.id, [])


def _valid_granularity(granularity: str) -> WorkloadGranularity:
    if granularity not in WORKLOAD_GRANULARITIES:
        raise _invalid("granularity", "Use week or month.")
    return cast(WorkloadGranularity, granularity)


async def workspace_workload(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    raw_filters: WorkloadFilters,
    granularity: str,
    date_from: date | None,
    date_to: date | None,
) -> WorkloadRead:
    """Workload for every caller-visible project in one workspace."""
    _workspace, role = await require_workspace_role(db, user, workspace_id, "viewer")
    filters = normalize_workload_filters(raw_filters)
    granularity_value = _valid_granularity(granularity)
    visible = await visible_project_ids(db, user, workspace_id)
    if visible is None:
        raise not_found("Workspace")
    scope_select = visible
    if filters.project_ids:
        scope_select = scope_select.where(Project.id.in_(filters.project_ids))
    project_ids = [
        int(project_id)
        for project_id in (await db.scalars(scope_select.order_by(Project.id))).all()
    ]
    visible_ids = set(project_ids)
    echo_project_ids = [pid for pid in filters.project_ids if pid in visible_ids]
    setting = await db.get(WorkloadSetting, workspace_id)
    return await _build_workload(
        db,
        user=user,
        workspace_id=workspace_id,
        project_id=None,
        echo_project_ids=echo_project_ids,
        scope_select=scope_select,
        filters=filters,
        granularity=granularity_value,
        date_from=date_from,
        date_to=date_to,
        setting=setting,
        can_manage=has_role(role, "admin"),
    )


async def project_workload(
    db: AsyncSession,
    user: User,
    project_id: int,
    raw_filters: WorkloadFilters,
    granularity: str,
    date_from: date | None,
    date_to: date | None,
) -> WorkloadRead:
    """Workload for one visible project (project members may read it)."""
    project, _role = await require_project_role(db, user, project_id, "viewer")
    filters = normalize_workload_filters(raw_filters)
    granularity_value = _valid_granularity(granularity)
    workspace_role = await workspace_role_for(db, user, project.workspace_id)
    setting = await db.get(WorkloadSetting, project.workspace_id)
    return await _build_workload(
        db,
        user=user,
        workspace_id=project.workspace_id,
        project_id=project.id,
        echo_project_ids=[],
        scope_select=select(Project.id).where(Project.id == project.id),
        filters=filters,
        granularity=granularity_value,
        date_from=date_from,
        date_to=date_to,
        setting=setting,
        can_manage=has_role(workspace_role, "admin"),
    )

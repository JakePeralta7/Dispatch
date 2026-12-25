"""Dashboard service: saved reports, widget config and aggregate queries.

A dashboard is a workspace-scoped saved report (filters + ordered widgets).
Every aggregate runs under two hard scopes that are never optional:

* ``Project.id.in_(visible_project_id_select(user))`` - project-private
  visibility, so a cross-project dashboard can only ever aggregate projects
  the caller may see (an invisible project is silently dropped, never an
  oracle);
* ``Task.deleted_at IS NULL`` - soft-deleted tasks never count.

Widget config is validated per kind by ``validate_widget_config``. Adding a
kind means extending the literal, the validator table and the result
renderer; the storage stays one JSONB column, so there is no migration.

The query budget is part of the contract (docs/dashboards.md): one scope
resolution plus at most four statements per widget. Tests count them.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import (
    Integer,
    Select,
    and_,
    delete,
    exists,
    func,
    null,
    or_,
    select,
)
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import conflict, forbidden, not_found, validation_error
from app.models import (
    CustomField,
    Dashboard,
    DashboardDefault,
    DashboardWidget,
    Goal,
    Portfolio,
    Project,
    Task,
    TaskAssignee,
    TaskCustomFieldValue,
    TaskStatus,
    TimeEntry,
    User,
    WorkloadCapacity,
    WorkloadSetting,
    utcnow,
)
from app.ordering import initial_key, key_between
from app.schemas.common import Items
from app.schemas.dashboards import (
    MAX_FILTER_PROJECTS,
    MAX_WIDGETS,
    BreakdownBucket,
    CompletionPoint,
    DashboardCreate,
    DashboardDataRead,
    DashboardDetailRead,
    DashboardFilters,
    DashboardPatch,
    DashboardRead,
    DashboardWidgetCreate,
    DashboardWidgetPatch,
    DashboardWidgetRead,
    OverdueData,
    OverdueTask,
    TimeRow,
    WidgetDataRead,
    WorkloadRow,
    dashboard_detail_read,
    dashboard_read,
    widget_read,
)
from app.schemas.workload import DEFAULT_WEEKLY_CAPACITY
from app.services import goals as goal_service
from app.services.authz import (
    admin_project_id_select,
    get_accessible_project,
    get_accessible_workspace,
    has_role,
    require_project_role,
    require_workspace_role,
    visible_project_id_select,
    visible_project_ids,
    workspace_role_for,
)
from app.services.dashboard_widget_registry import (
    WIDGET_SPECS,
    DashboardWidgetSpec,
    WidgetComputeContext,
    WidgetReferenceValidationContext,
    freeze_widget_registry,
    register_widget_spec,
)
from app.vocabularies import (
    DASHBOARD_COUNT_GROUPS,
    DASHBOARD_INTERVALS,
    DASHBOARD_TIME_GROUPS,
    DASHBOARD_WIDGET_KINDS,
)

#: Priority severity, most urgent first (buckets keep this order).
_PRIORITY_ORDER: tuple[str, ...] = ("urgent", "high", "medium", "low", "none")
#: Completion buckets are capped so a decade-long date range stays cheap.
MAX_COMPLETION_BUCKETS = 400
#: Bound one overdue task list (the config limit is validated separately).
MAX_OVERDUE_LIMIT = 50
#: Hard cap on one list of status/assignee filter ids.
MAX_FILTER_IDS = 200


# --- errors and small helpers -------------------------------------------------


def _invalid(field: str, detail: str, code: str = "validation_error") -> Exception:
    return validation_error(code, "Request validation failed.", field, detail)


def _unique(values: Iterable[int]) -> list[int]:
    seen: set[int] = set()
    result: list[int] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError:
        raise _invalid(
            "filters.timezone", "Use an IANA timezone name, e.g. Europe/Berlin."
        ) from None


def normalize_filters(raw: DashboardFilters) -> DashboardFilters:
    """Validate and normalise one filter object (422 on any violation)."""
    _zone(raw.timezone)
    if raw.date_from is not None and raw.date_to is not None and raw.date_from > raw.date_to:
        raise _invalid("filters.date_to", "date_to must not be before date_from.")
    # date_to + 1 day is the exclusive completion bound; the last calendar day
    # has no successor and a window starting near it would overflow. Reject
    # both up front instead of raising OverflowError while reading a report.
    if raw.date_to == date.max or (
        raw.date_from is not None
        and raw.date_to is None
        and raw.date_from > date.max - timedelta(days=365)
    ):
        raise _invalid("filters.date_to", "Date range is too large.")
    project_ids = _unique(raw.project_ids)
    if len(project_ids) > MAX_FILTER_PROJECTS:
        raise _invalid("filters.project_ids", f"At most {MAX_FILTER_PROJECTS} projects.")
    status_ids = _unique(raw.status_ids)
    assignee_ids = _unique(raw.assignee_ids)
    for field, values in (("status_ids", status_ids), ("assignee_ids", assignee_ids)):
        if len(values) > MAX_FILTER_IDS:
            raise _invalid(f"filters.{field}", f"At most {MAX_FILTER_IDS} ids.")
    # Only five priority values exist; a repeat only inflates the stored JSON
    # and the SQL IN list.
    priority = list(dict.fromkeys(raw.priority))
    return DashboardFilters(
        project_ids=project_ids,
        status_ids=status_ids,
        assignee_ids=assignee_ids,
        priority=priority,
        date_from=raw.date_from,
        date_to=raw.date_to,
        include_subtasks=raw.include_subtasks,
        timezone=raw.timezone,
    )


async def _validate_project_scope(
    db: AsyncSession, user: User, workspace_id: int, project_ids: Sequence[int]
) -> None:
    """Every pinned project must be visible and inside the dashboard workspace.

    Missing, invisible and other-workspace ids all raise the same 422 so the
    filter can never oracle project existence.
    """
    if not project_ids:
        return
    visible = await visible_project_ids(db, user, workspace_id)
    if visible is None:
        raise not_found("Workspace")
    found = set((await db.scalars(visible.where(Project.id.in_(project_ids)))).all())
    if found != set(project_ids):
        raise _invalid("filters.project_ids", "That project does not exist.")


def _check_sharing(sharing: str, project_id: int | None) -> None:
    if sharing == "project" and project_id is None:
        raise _invalid("project_id", "A project-shared dashboard needs a project_id.")
    if sharing != "project" and project_id is not None:
        raise _invalid("project_id", "project_id is only valid for project-shared dashboards.")


# --- widget config ------------------------------------------------------------


def _int_option(
    raw: dict[str, object], key: str, default: int, *, minimum: int, maximum: int
) -> int:
    value = raw.get(key, default)
    if type(value) is not int or not minimum <= value <= maximum:
        raise _invalid(f"config.{key}", f"Use an integer between {minimum} and {maximum}.")
    return value


def _bool_option(raw: dict[str, object], key: str, default: bool) -> bool:
    value = raw.get(key, default)
    if type(value) is not bool:
        raise _invalid(f"config.{key}", "Use true or false.")
    return value


def _reject_unknown_config(config: dict[str, object], allowed: set[str]) -> None:
    unknown = set(config) - allowed
    if unknown:
        raise _invalid(f"config.{sorted(unknown)[0]}", "Unknown widget config key.")


def _validate_count_config(raw: dict[str, object] | None) -> dict[str, object]:
    config = dict(raw or {})
    _reject_unknown_config(config, {"group_by", "field_id"})
    group = config.get("group_by", "status")
    if group not in DASHBOARD_COUNT_GROUPS:
        raise _invalid("config.group_by", "Use one of " + ", ".join(DASHBOARD_COUNT_GROUPS) + ".")
    field_id = config.get("field_id")
    if group == "custom_field":
        if type(field_id) is not int or field_id < 1:
            raise _invalid("config.field_id", "Custom-field grouping needs a field_id.")
        return {"group_by": group, "field_id": field_id}
    if field_id is not None:
        raise _invalid("config.field_id", "field_id is only valid with group_by=custom_field.")
    return {"group_by": group}


def _validate_completion_config(raw: dict[str, object] | None) -> dict[str, object]:
    config = dict(raw or {})
    _reject_unknown_config(config, {"interval", "window_days"})
    interval = config.get("interval", "day")
    if interval not in DASHBOARD_INTERVALS:
        raise _invalid("config.interval", "Use one of " + ", ".join(DASHBOARD_INTERVALS) + ".")
    window = _int_option(config, "window_days", 30, minimum=1, maximum=365)
    return {"interval": interval, "window_days": window}


def _validate_overdue_config(raw: dict[str, object] | None) -> dict[str, object]:
    config = dict(raw or {})
    _reject_unknown_config(config, {"mode", "horizon_days", "limit"})
    mode = config.get("mode", "overdue")
    if mode not in ("overdue", "upcoming"):
        raise _invalid("config.mode", "Use overdue or upcoming.")
    horizon = _int_option(config, "horizon_days", 7, minimum=1, maximum=365)
    limit = _int_option(config, "limit", 10, minimum=1, maximum=MAX_OVERDUE_LIMIT)
    return {"mode": mode, "horizon_days": horizon, "limit": limit}


def _validate_workload_config(raw: dict[str, object] | None) -> dict[str, object]:
    config = dict(raw or {})
    _reject_unknown_config(config, {"include_estimate"})
    return {"include_estimate": _bool_option(config, "include_estimate", True)}


def _validate_goal_config(raw: dict[str, object] | None) -> dict[str, object]:
    config = dict(raw or {})
    _reject_unknown_config(config, {"goal_id"})
    goal_id = config.get("goal_id")
    if type(goal_id) is not int or goal_id < 1:
        raise _invalid("config.goal_id", "A goal widget needs a goal_id.")
    return {"goal_id": goal_id}


def _validate_portfolio_config(raw: dict[str, object] | None) -> dict[str, object]:
    config = dict(raw or {})
    _reject_unknown_config(config, {"portfolio_id"})
    portfolio_id = config.get("portfolio_id")
    if type(portfolio_id) is not int or portfolio_id < 1:
        raise _invalid("config.portfolio_id", "A portfolio widget needs a portfolio_id.")
    return {"portfolio_id": portfolio_id}


def _validate_time_config(raw: dict[str, object] | None) -> dict[str, object]:
    config = dict(raw or {})
    _reject_unknown_config(config, {"group_by"})
    group = config.get("group_by", "user")
    if group not in DASHBOARD_TIME_GROUPS:
        raise _invalid(
            "config.group_by",
            "Use one of " + ", ".join(DASHBOARD_TIME_GROUPS) + ".",
        )
    return {"group_by": group}


def validate_widget_config(kind: str, raw: dict[str, object] | None) -> dict[str, object]:
    """Validate one widget config against its registered spec."""
    spec = WIDGET_SPECS.get(kind)
    if spec is None:
        raise _invalid("kind", "Unsupported widget kind.")
    return spec.validate(raw)


_DEFAULT_TITLES: dict[str, str] = {
    "count:status": "Tasks by status",
    "count:assignee": "Tasks by assignee",
    "count:priority": "Tasks by priority",
    "count:custom_field": "Tasks by field",
    "completion": "Completed over time",
    "overdue": "Overdue and upcoming",
    "workload": "Workload by assignee",
    "goal": "Goal progress",
    "portfolio": "Portfolio health",
    "time": "Tracked time",
}


def _count_widget_title(config: dict[str, object]) -> str:
    return _DEFAULT_TITLES[f"count:{config.get('group_by', 'status')}"]


def _constant_title(key: str) -> Callable[[dict[str, object]], str]:
    def handler(_config: dict[str, object]) -> str:
        return _DEFAULT_TITLES[key]

    return handler


def _default_widget_title(kind: str, config: dict[str, object]) -> str:
    spec = WIDGET_SPECS.get(kind)
    if spec is None:
        raise _invalid("kind", "Unsupported widget kind.")
    return spec.default_title(config)


async def _validate_goal_references(ctx: WidgetReferenceValidationContext) -> None:
    if not has_role(await workspace_role_for(ctx.db, ctx.user, ctx.workspace_id), "viewer"):
        raise _invalid("config.goal_id", "That goal does not exist.")
    goal = await ctx.db.get(Goal, cast(int, ctx.config.get("goal_id", 0)))
    if goal is None or goal.workspace_id != ctx.workspace_id:
        raise _invalid("config.goal_id", "That goal does not exist.")


async def _validate_portfolio_references(ctx: WidgetReferenceValidationContext) -> None:
    if not has_role(await workspace_role_for(ctx.db, ctx.user, ctx.workspace_id), "viewer"):
        raise _invalid("config.portfolio_id", "That portfolio does not exist.")
    portfolio = await ctx.db.get(Portfolio, cast(int, ctx.config.get("portfolio_id", 0)))
    if portfolio is None or portfolio.workspace_id != ctx.workspace_id:
        raise _invalid("config.portfolio_id", "That portfolio does not exist.")


async def _validate_count_references(ctx: WidgetReferenceValidationContext) -> None:
    if ctx.config.get("group_by") != "custom_field":
        return
    field = await ctx.db.get(CustomField, cast(int, ctx.config["field_id"]))
    if field is None or field.workspace_id != ctx.workspace_id:
        raise _invalid("config.field_id", "That custom field does not exist.")


async def _validate_widget_field(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    kind: str,
    config: dict[str, object],
) -> None:
    """A widget's referenced field/goal/portfolio must belong to the workspace.

    Goal/portfolio targets also require workspace membership: a project-scoped
    dashboard admin who is not a workspace member must not be able to probe
    goal/portfolio ids (existing vs missing) through widget validation.
    """
    spec = WIDGET_SPECS.get(kind)
    if spec is None or spec.validate_references is None:
        return
    await spec.validate_references(
        WidgetReferenceValidationContext(
            db=db,
            user=user,
            workspace_id=workspace_id,
            config=config,
        )
    )


# --- dashboard reads ----------------------------------------------------------


async def _owner_name(db: AsyncSession, user_id: int) -> str | None:
    name = await db.scalar(select(User.display_name).where(User.id == user_id))
    return None if name is None else str(name)


async def _widget_counts(db: AsyncSession, dashboard_ids: Sequence[int]) -> dict[int, int]:
    if not dashboard_ids:
        return {}
    rows = await db.execute(
        select(DashboardWidget.dashboard_id, func.count())
        .where(DashboardWidget.dashboard_id.in_(dashboard_ids))
        .group_by(DashboardWidget.dashboard_id)
    )
    return {int(dashboard_id): int(count) for dashboard_id, count in rows.all()}


async def _default_dashboard_ids(db: AsyncSession, user_id: int) -> dict[int, int]:
    rows = await db.execute(
        select(DashboardDefault.workspace_id, DashboardDefault.dashboard_id).where(
            DashboardDefault.user_id == user_id
        )
    )
    return {int(workspace_id): int(dashboard_id) for workspace_id, dashboard_id in rows.all()}


async def _is_default(db: AsyncSession, user_id: int, row: Dashboard) -> bool:
    stored = await db.get(DashboardDefault, (user_id, row.workspace_id))
    return stored is not None and stored.dashboard_id == row.id


async def _widgets(db: AsyncSession, dashboard_id: int) -> list[DashboardWidget]:
    return list(
        (
            await db.scalars(
                select(DashboardWidget)
                .where(DashboardWidget.dashboard_id == dashboard_id)
                .order_by(DashboardWidget.position_key, DashboardWidget.id)
            )
        ).all()
    )


async def _can_write(db: AsyncSession, user: User, row: Dashboard) -> bool:
    """Whether the caller may edit/delete: owner or admin+ of the sharing scope."""
    if row.user_id == user.id:
        return True
    if row.sharing == "project" and row.project_id is not None:
        pair = await get_accessible_project(db, user, row.project_id)
        return pair is not None and has_role(pair[1], "admin")
    if row.sharing == "workspace":
        if await get_accessible_workspace(db, user, row.workspace_id) is None:
            return False
        role = await workspace_role_for(db, user, row.workspace_id)
        return has_role(role, "admin")
    return False


async def _detail(db: AsyncSession, user: User, row: Dashboard) -> DashboardDetailRead:
    return dashboard_detail_read(
        row,
        await _widgets(db, row.id),
        owner_display_name=await _owner_name(db, row.user_id),
        is_default=await _is_default(db, user.id, row),
        can_write=await _can_write(db, user, row),
    )


async def _visible_dashboard(db: AsyncSession, user: User, dashboard_id: int) -> Dashboard:
    """A dashboard the caller may read; everything else is the uniform 404."""
    row = await db.get(Dashboard, dashboard_id)
    if row is None:
        raise not_found("Dashboard")
    if row.user_id == user.id:
        return row
    if row.sharing == "project" and row.project_id is not None:
        if await get_accessible_project(db, user, row.project_id) is not None:
            return row
    elif row.sharing == "workspace":
        if await get_accessible_workspace(db, user, row.workspace_id) is None:
            raise not_found("Dashboard")
        # Membership alone is not enough: a guest ranks below viewer and
        # workspace-shared dashboards are workspace-wide data.
        role = await workspace_role_for(db, user, row.workspace_id)
        if has_role(role, "viewer"):
            return row
    raise not_found("Dashboard")


async def _dashboard_for_write(db: AsyncSession, user: User, dashboard_id: int) -> Dashboard:
    """Lock a dashboard for update; owner or admin+ of its sharing scope."""
    row = await db.scalar(select(Dashboard).where(Dashboard.id == dashboard_id).with_for_update())
    if row is None:
        raise not_found("Dashboard")
    if row.user_id == user.id:
        return row
    if row.sharing == "project" and row.project_id is not None:
        pair = await get_accessible_project(db, user, row.project_id)
        if pair is None:
            raise not_found("Dashboard")
        if not has_role(pair[1], "admin"):
            raise forbidden()
        return row
    if row.sharing == "workspace":
        if await get_accessible_workspace(db, user, row.workspace_id) is None:
            raise not_found("Dashboard")
        role = await workspace_role_for(db, user, row.workspace_id)
        if not has_role(role, "admin"):
            raise forbidden()
        return row
    raise not_found("Dashboard")


async def list_dashboards(db: AsyncSession, user: User, workspace_id: int) -> Items[DashboardRead]:
    """Dashboards of one workspace the caller can read, plus their defaults."""
    _workspace, workspace_role = await require_workspace_role(db, user, workspace_id, "viewer")
    shared = or_(
        Dashboard.sharing == "workspace",
        and_(
            Dashboard.sharing == "project",
            Dashboard.project_id.in_(visible_project_id_select(user)),
        ),
    )
    rows = list(
        (
            await db.scalars(
                select(Dashboard)
                .where(Dashboard.workspace_id == workspace_id)
                .where(or_(Dashboard.user_id == user.id, shared))
                .order_by(Dashboard.name, Dashboard.id)
            )
        ).all()
    )
    counts = await _widget_counts(db, [row.id for row in rows])
    defaults = await _default_dashboard_ids(db, user.id)
    names: dict[int, str] = {}
    owner_ids = {row.user_id for row in rows}
    if owner_ids:
        pairs = await db.execute(select(User.id, User.display_name).where(User.id.in_(owner_ids)))
        names = {int(user_id): str(name) for user_id, name in pairs.all()}
    return Items(
        items=[
            dashboard_read(
                row,
                owner_display_name=names.get(row.user_id),
                is_default=defaults.get(row.workspace_id) == row.id,
                # Conservative in the list (owner or workspace admin); the
                # detail read is authoritative for project-shared rows.
                can_write=row.user_id == user.id
                or (row.sharing == "workspace" and has_role(workspace_role, "admin")),
                widget_count=counts.get(row.id, 0),
            )
            for row in rows
        ]
    )


async def get_dashboard(db: AsyncSession, user: User, dashboard_id: int) -> DashboardDetailRead:
    """One readable dashboard with its ordered widgets."""
    return await _detail(db, user, await _visible_dashboard(db, user, dashboard_id))


async def create_dashboard(
    db: AsyncSession, user: User, workspace_id: int, payload: DashboardCreate
) -> DashboardDetailRead:
    """Create a dashboard (and optionally its first widgets) for the caller."""
    await require_workspace_role(db, user, workspace_id, "viewer")
    filters = normalize_filters(payload.filters)
    await _validate_project_scope(db, user, workspace_id, filters.project_ids)
    _check_sharing(payload.sharing, payload.project_id)
    if payload.project_id is not None:
        pair = await get_accessible_project(db, user, payload.project_id)
        if pair is None or pair[0].workspace_id != workspace_id:
            raise _invalid("project_id", "That project does not exist.")
    if len(payload.widgets) > MAX_WIDGETS:
        raise _invalid("widgets", f"At most {MAX_WIDGETS} widgets.")
    prepared: list[tuple[str, str, dict[str, object]]] = []
    for widget in payload.widgets:
        config = validate_widget_config(widget.kind, widget.config)
        await _validate_widget_field(db, user, workspace_id, widget.kind, config)
        prepared.append(
            (widget.kind, widget.title or _default_widget_title(widget.kind, config), config)
        )
    row = Dashboard(
        workspace_id=workspace_id,
        project_id=payload.project_id,
        user_id=user.id,
        name=payload.name,
        description=payload.description,
        sharing=payload.sharing,
        filters=filters.model_dump(mode="json"),
    )
    db.add(row)
    await db.flush()
    position = initial_key()
    for kind, title, config in prepared:
        db.add(
            DashboardWidget(
                dashboard_id=row.id,
                kind=kind,
                title=title,
                config=config,
                position_key=position,
            )
        )
        position = key_between(position, None)
    await db.commit()
    await db.refresh(row)
    return await _detail(db, user, row)


async def update_dashboard(
    db: AsyncSession, user: User, dashboard_id: int, payload: DashboardPatch
) -> DashboardDetailRead:
    """Patch name/description/sharing/filters; a stale version is a 409."""
    row = await _dashboard_for_write(db, user, dashboard_id)
    was_sharing, was_project_id = row.sharing, row.project_id
    data = payload.model_dump(exclude_unset=True)
    if data.get("version") is not None and data["version"] != row.version:
        raise conflict(
            "version_conflict", "This dashboard changed on the server; reload and retry."
        )
    data.pop("version", None)
    changed = False
    if "name" in data:
        if data["name"] is None:
            raise _invalid("name", "Input should be a string.")
        if data["name"] != row.name:
            row.name = data["name"]
            changed = True
    if "description" in data and data["description"] != row.description:
        row.description = data["description"]
        changed = True
    sharing = row.sharing
    project_id = row.project_id
    if data.get("sharing") is not None:
        sharing = data["sharing"]
    if "project_id" in data:
        project_id = data["project_id"]
    elif sharing != "project":
        # Leaving project sharing drops its scope: callers do not have to send
        # an explicit null in the same PATCH (the MCP update tool cannot).
        project_id = None
    _check_sharing(sharing, project_id)
    if project_id != row.project_id:
        if project_id is not None:
            pair = await get_accessible_project(db, user, project_id)
            if pair is None or pair[0].workspace_id != row.workspace_id:
                raise _invalid("project_id", "That project does not exist.")
        row.project_id = project_id
        changed = True
    if sharing != row.sharing:
        row.sharing = sharing
        changed = True
    if data.get("filters") is not None:
        filters = normalize_filters(DashboardFilters.model_validate(data["filters"]))
        await _validate_project_scope(db, user, row.workspace_id, filters.project_ids)
        if filters.model_dump(mode="json") != row.filters:
            row.filters = filters.model_dump(mode="json")
            changed = True
    if sharing != was_sharing or project_id != was_project_id:
        # Narrowing the scope can hide the dashboard from users who pinned it
        # as their default; they could not even clear that stale row (the clear
        # endpoint requires readability), so drop every non-owner default on a
        # scope change. Users can pin it again when they can still read it.
        await db.execute(
            delete(DashboardDefault).where(
                DashboardDefault.dashboard_id == row.id,
                DashboardDefault.user_id != row.user_id,
            )
        )
    if changed:
        row.version += 1
    await db.commit()
    await db.refresh(row)
    return await _detail(db, user, row)


async def delete_dashboard(db: AsyncSession, user: User, dashboard_id: int) -> None:
    """Delete a dashboard (widgets and defaults cascade in the database)."""
    row = await _dashboard_for_write(db, user, dashboard_id)
    await db.delete(row)
    await db.commit()


async def set_default_dashboard(db: AsyncSession, user: User, dashboard_id: int) -> DashboardRead:
    """Make a readable dashboard the caller's default for its workspace."""
    row = await _visible_dashboard(db, user, dashboard_id)
    statement = (
        pg_insert(DashboardDefault)
        .values(user_id=user.id, workspace_id=row.workspace_id, dashboard_id=row.id)
        .on_conflict_do_update(
            index_elements=[DashboardDefault.user_id, DashboardDefault.workspace_id],
            set_={"dashboard_id": row.id, "updated_at": func.now()},
        )
    )
    await db.execute(statement)
    await db.commit()
    return dashboard_read(
        row,
        owner_display_name=await _owner_name(db, row.user_id),
        is_default=True,
        can_write=await _can_write(db, user, row),
        widget_count=(await _widget_counts(db, [row.id])).get(row.id, 0),
    )


async def clear_default_dashboard(db: AsyncSession, user: User, dashboard_id: int) -> None:
    """Clear the caller's default when it points at this dashboard."""
    row = await _visible_dashboard(db, user, dashboard_id)
    stored = await db.get(DashboardDefault, (user.id, row.workspace_id))
    if stored is not None and stored.dashboard_id == row.id:
        await db.delete(stored)
        await db.commit()


# --- widgets ------------------------------------------------------------------


async def _widget_for_write(
    db: AsyncSession, user: User, dashboard_id: int, widget_id: int
) -> tuple[Dashboard, DashboardWidget]:
    row = await _dashboard_for_write(db, user, dashboard_id)
    widget = await db.scalar(
        select(DashboardWidget)
        .where(
            DashboardWidget.id == widget_id,
            DashboardWidget.dashboard_id == row.id,
        )
        .with_for_update()
    )
    if widget is None:
        raise not_found("Dashboard widget")
    return row, widget


def _position_key(siblings: Sequence[DashboardWidget], position: int | None) -> str:
    """A key for *position* among *siblings* (None appends)."""
    if position is None or position >= len(siblings):
        return key_between(siblings[-1].position_key if siblings else None, None)
    index = max(position, 0)
    before = siblings[index - 1].position_key if index > 0 else None
    after = siblings[index].position_key
    return key_between(before, after)


async def create_widget(
    db: AsyncSession,
    user: User,
    dashboard_id: int,
    payload: DashboardWidgetCreate,
) -> DashboardWidgetRead:
    """Add one widget at an optional index."""
    row = await _dashboard_for_write(db, user, dashboard_id)
    config = validate_widget_config(payload.kind, payload.config)
    await _validate_widget_field(db, user, row.workspace_id, payload.kind, config)
    siblings = await _widgets(db, row.id)
    if len(siblings) >= MAX_WIDGETS:
        raise _invalid("widgets", f"At most {MAX_WIDGETS} widgets.")
    widget = DashboardWidget(
        dashboard_id=row.id,
        kind=payload.kind,
        title=payload.title or _default_widget_title(payload.kind, config),
        config=config,
        position_key=_position_key(siblings, payload.position),
    )
    db.add(widget)
    await db.commit()
    await db.refresh(widget)
    return widget_read(widget)


async def update_widget(
    db: AsyncSession,
    user: User,
    dashboard_id: int,
    widget_id: int,
    payload: DashboardWidgetPatch,
) -> DashboardWidgetRead:
    """Patch title/config/position; a stale widget version is a 409."""
    row, widget = await _widget_for_write(db, user, dashboard_id, widget_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("version") is not None and data["version"] != widget.version:
        raise conflict("version_conflict", "This widget changed on the server; reload and retry.")
    data.pop("version", None)
    changed = False
    if data.get("title") is not None and data["title"] != widget.title:
        widget.title = data["title"]
        changed = True
    if data.get("config") is not None:
        config = validate_widget_config(widget.kind, data["config"])
        await _validate_widget_field(db, user, row.workspace_id, widget.kind, config)
        if config != widget.config:
            widget.config = config
            changed = True
    if data.get("position") is not None:
        siblings = [item for item in await _widgets(db, dashboard_id) if item.id != widget.id]
        position = min(int(data["position"]), len(siblings))
        key = _position_key(siblings, position)
        if key != widget.position_key:
            widget.position_key = key
            changed = True
    if changed:
        widget.version += 1
    await db.commit()
    await db.refresh(widget)
    return widget_read(widget)


async def delete_widget(db: AsyncSession, user: User, dashboard_id: int, widget_id: int) -> None:
    """Delete one widget."""
    _row, widget = await _widget_for_write(db, user, dashboard_id, widget_id)
    await db.delete(widget)
    await db.commit()


# --- aggregate scope ----------------------------------------------------------


def _day_start(day: date, zone: ZoneInfo) -> datetime:
    """UTC instant of local midnight for *day* in *zone*."""
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)


def _exclusive_end(day: date, zone: ZoneInfo) -> datetime:
    """UTC instant after *day* (clamped at the calendar's last day)."""
    if day >= date.max:
        return datetime.max.replace(tzinfo=UTC)
    return _day_start(day + timedelta(days=1), zone)


async def _scope_project_ids(
    db: AsyncSession, user: User, workspace_id: int, filters: DashboardFilters
) -> tuple[list[int], Select[int]]:
    """The visible project ids this dashboard may aggregate, and their select.

    Visibility comes from ``visible_project_id_select`` (not a workspace
    membership check): a project-shared dashboard is readable by project
    members who are not workspace members, and the workspace id only bounds
    which projects the report may aggregate.
    """
    visible = (
        select(Project.id)
        .where(Project.workspace_id == workspace_id)
        .where(Project.id.in_(visible_project_id_select(user)))
    )
    if filters.project_ids:
        visible = visible.where(Project.id.in_(filters.project_ids))
    ids = [int(project_id) for project_id in (await db.scalars(visible.order_by(Project.id))).all()]
    # Widgets embed the visibility subquery, not the resolved id list: a
    # workspace with thousands of projects stays a subquery instead of
    # thousands of bind parameters per widget statement.
    return ids, select(Project.id).where(Project.id.in_(visible))


def _project_scope(project_id: int) -> tuple[list[int], Select[int]]:
    return [project_id], select(Project.id).where(Project.id == project_id)


def _task_scope(
    scope: Select[int], filters: DashboardFilters, *, for_completion: bool = False
) -> Select[int]:
    """Task ids in *scope* matching the filters (soft-deleted tasks excluded)."""
    stmt = select(Task.id).where(Task.deleted_at.is_(None), Task.project_id.in_(scope))
    if not filters.include_subtasks:
        stmt = stmt.where(Task.parent_task_id.is_(None))
    if filters.status_ids:
        stmt = stmt.where(Task.status_id.in_(filters.status_ids))
    if filters.priority:
        stmt = stmt.where(Task.priority.in_(filters.priority))
    if filters.assignee_ids:
        stmt = stmt.where(
            Task.id.in_(
                select(TaskAssignee.task_id).where(TaskAssignee.user_id.in_(filters.assignee_ids))
            )
        )
    if for_completion:
        zone = _zone(filters.timezone)
        if filters.date_from is not None:
            stmt = stmt.where(Task.completed_at >= _day_start(filters.date_from, zone))
        if filters.date_to is not None:
            stmt = stmt.where(Task.completed_at < _exclusive_end(filters.date_to, zone))
    else:
        if filters.date_from is not None:
            stmt = stmt.where(Task.due_date >= filters.date_from)
        if filters.date_to is not None:
            stmt = stmt.where(Task.due_date <= filters.date_to)
    return stmt


async def _task_total(db: AsyncSession, scope: Select[int]) -> int:
    return int(await db.scalar(select(func.count()).select_from(scope.subquery())) or 0)


# --- count widgets ------------------------------------------------------------


async def _count_by_status(
    db: AsyncSession, scope: Select[int]
) -> tuple[int, list[BreakdownBucket]]:
    rows = await db.execute(
        select(TaskStatus.id, TaskStatus.name, func.count())
        .select_from(Task)
        .join(TaskStatus, TaskStatus.id == Task.status_id)
        .where(Task.id.in_(scope))
        .group_by(TaskStatus.id, TaskStatus.name, TaskStatus.position_key)
        .order_by(TaskStatus.position_key, TaskStatus.id)
    )
    buckets = [
        BreakdownBucket(key=str(status_id), label=str(name), count=int(count))
        for status_id, name, count in rows.all()
    ]
    return sum(bucket.count for bucket in buckets), buckets


async def _count_by_assignee(
    db: AsyncSession, scope: Select[int]
) -> tuple[int, list[BreakdownBucket]]:
    rows = await db.execute(
        select(TaskAssignee.user_id, User.display_name, func.count(func.distinct(Task.id)))
        .select_from(Task)
        .outerjoin(TaskAssignee, TaskAssignee.task_id == Task.id)
        .outerjoin(User, User.id == TaskAssignee.user_id)
        .where(Task.id.in_(scope))
        .group_by(TaskAssignee.user_id, User.display_name)
        .order_by(User.display_name.asc().nulls_last(), TaskAssignee.user_id.asc().nulls_last())
    )
    buckets = [
        BreakdownBucket(
            key=None if user_id is None else str(user_id),
            label="Unassigned" if user_id is None else str(name),
            count=int(count),
        )
        for user_id, name, count in rows.all()
    ]
    return await _task_total(db, scope), buckets


async def _count_by_priority(
    db: AsyncSession, scope: Select[int]
) -> tuple[int, list[BreakdownBucket]]:
    rows = await db.execute(
        select(Task.priority, func.count()).where(Task.id.in_(scope)).group_by(Task.priority)
    )
    counts = {str(priority): int(count) for priority, count in rows.all()}
    buckets = [
        BreakdownBucket(key=priority, label=priority.capitalize(), count=counts[priority])
        for priority in _PRIORITY_ORDER
        if counts.get(priority, 0) > 0
    ]
    return sum(counts.values()), buckets


def _option_labels(field: CustomField) -> dict[str, str]:
    labels: dict[str, str] = {}
    for option in field.options or []:
        if isinstance(option, dict) and "id" in option:
            labels[str(option["id"])] = str(option.get("label", option["id"]))
    return labels


def _field_key(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value)


async def _count_by_field(
    db: AsyncSession, scope: Select[int], field: CustomField
) -> tuple[int, list[BreakdownBucket]]:
    total = await _task_total(db, scope)
    labels = _option_labels(field)
    field_type = str(field.field_type)
    counts: list[tuple[object, int]] = []
    with_value = 0
    if field_type == "multi_select":
        # Group by the exact option array, then explode in Python: a task with
        # two options counts in both buckets without a set-returning join.
        rows = await db.execute(
            select(TaskCustomFieldValue.option_ids, func.count())
            .where(
                TaskCustomFieldValue.task_id.in_(scope),
                TaskCustomFieldValue.field_id == field.id,
            )
            .group_by(TaskCustomFieldValue.option_ids)
        )
        exploded: dict[str, int] = {}
        with_value = 0
        for option_ids, count in rows.all():
            with_value += int(count)
            for option_id in option_ids or ():
                exploded[str(option_id)] = exploded.get(str(option_id), 0) + int(count)
        counts = [(option_id, count) for option_id, count in exploded.items()]
    else:
        column = {
            "text": TaskCustomFieldValue.value_text,
            "number": TaskCustomFieldValue.value_number,
            "date": TaskCustomFieldValue.value_date,
            "single_select": TaskCustomFieldValue.value_text,
            "checkbox": TaskCustomFieldValue.value_bool,
        }.get(field_type)
        if column is None:
            return total, []
        rows = await db.execute(
            select(column, func.count())
            .where(
                TaskCustomFieldValue.task_id.in_(scope),
                TaskCustomFieldValue.field_id == field.id,
            )
            .group_by(column)
        )
        counts = [(value, int(count)) for value, count in rows.all()]
        with_value = sum(count for _value, count in counts)
    buckets: list[BreakdownBucket] = []
    for value, count in counts:
        key = _field_key(value)
        if key is None:
            continue
        if field_type in ("single_select", "multi_select"):
            label = labels.get(key, key)
        elif field_type == "checkbox":
            label = "Checked" if key == "true" else "Unchecked"
        else:
            label = key
        buckets.append(BreakdownBucket(key=key, label=label, count=count))
    if field_type in ("single_select", "multi_select"):
        order = {option_id: index for index, option_id in enumerate(labels)}
        buckets.sort(
            key=lambda bucket: (order.get(cast(str, bucket.key), len(order)), bucket.label)
        )
    elif field_type == "checkbox":
        buckets.sort(key=lambda bucket: (bucket.key != "true", bucket.label))
    else:
        buckets.sort(key=lambda bucket: (-bucket.count, bucket.label))
    missing = total - with_value
    if missing > 0:
        buckets.append(BreakdownBucket(key=None, label="No value", count=missing))
    return total, buckets


# --- completion widget --------------------------------------------------------


def _floor_bucket(day: date, interval: str) -> date:
    if interval == "week":
        return day - timedelta(days=day.weekday())
    if interval == "month":
        return day.replace(day=1)
    return day


def _previous_bucket(day: date, interval: str) -> date:
    if interval == "week":
        return day - timedelta(days=7)
    if interval == "month":
        return (day.replace(day=1) - timedelta(days=1)).replace(day=1)
    return day - timedelta(days=1)


def _bucket_days(start: date, end: date, interval: str) -> list[date]:
    """Bucket starts covering start..end, keeping the most recent MAX."""
    points: list[date] = []
    current = _floor_bucket(end, interval)
    first = _floor_bucket(start, interval)
    while current >= first and len(points) < MAX_COMPLETION_BUCKETS:
        points.append(current)
        current = _previous_bucket(current, interval)
    return list(reversed(points))


async def _completion_widget(
    db: AsyncSession, scope: Select[int], filters: DashboardFilters, config: dict[str, object]
) -> tuple[int, list[CompletionPoint]]:
    interval = str(config.get("interval", "day"))
    window = cast(int, config.get("window_days", 30))
    zone = _zone(filters.timezone)
    today = datetime.now(zone).date()
    if filters.date_from is not None and filters.date_to is not None:
        start, end = filters.date_from, filters.date_to
    elif filters.date_from is not None:
        start = filters.date_from
        end = start + timedelta(days=window - 1)
    elif filters.date_to is not None:
        end = filters.date_to
        start = end - timedelta(days=window - 1)
    else:
        end = today
        start = end - timedelta(days=window - 1)
    if start > end:
        start, end = end, start
    points = _bucket_days(start, end, interval)
    if not points:
        return 0, []
    bucket_expr = func.date_trunc(interval, func.timezone(filters.timezone, Task.completed_at))
    rows = await db.execute(
        select(bucket_expr, func.count())
        .where(
            Task.id.in_(scope),
            Task.completed_at.is_not(None),
            # Exact window start, not the floored first bucket: a week/month
            # bucket that begins before the range must not count earlier work.
            Task.completed_at >= _day_start(start, zone),
            Task.completed_at < _exclusive_end(end, zone),
        )
        .group_by(bucket_expr)
    )
    counted: dict[date, int] = {}
    for bucket, count in rows.all():
        if isinstance(bucket, datetime):
            counted[bucket.date()] = int(count)
    completion = [
        CompletionPoint(bucket=point, completed=counted.get(point, 0)) for point in points
    ]
    return sum(point.completed for point in completion), completion


# --- overdue / upcoming widget --------------------------------------------------


async def _overdue_widget(
    db: AsyncSession, scope: Select[int], filters: DashboardFilters, config: dict[str, object]
) -> tuple[int, OverdueData]:
    zone = _zone(filters.timezone)
    today = datetime.now(zone).date()
    horizon = today + timedelta(days=cast(int, config.get("horizon_days", 7)))
    mode = str(config.get("mode", "overdue"))
    limit = cast(int, config.get("limit", 10))
    open_task = (Task.id.in_(scope), Task.completed_at.is_(None))
    overdue_count, upcoming_count = (
        await db.execute(
            select(
                func.count().filter(Task.due_date < today),
                func.count().filter(and_(Task.due_date >= today, Task.due_date <= horizon)),
            ).where(*open_task)
        )
    ).one()
    condition = (
        Task.due_date < today
        if mode == "overdue"
        else and_(Task.due_date >= today, Task.due_date <= horizon)
    )
    rows = (
        await db.execute(
            select(
                Task.id,
                Task.task_number,
                Task.title,
                Task.due_date,
                Project.id,
                Project.name,
                Project.key_prefix,
                TaskStatus.name,
            )
            .join(Project, Project.id == Task.project_id)
            .join(TaskStatus, TaskStatus.id == Task.status_id)
            .where(*open_task, condition)
            .order_by(Task.due_date, Task.id)
            .limit(limit)
        )
    ).all()
    task_ids = [int(row[0]) for row in rows]
    names: dict[int, list[str]] = {}
    if task_ids:
        assignee_rows = await db.execute(
            select(TaskAssignee.task_id, User.display_name)
            .join(User, User.id == TaskAssignee.user_id)
            .where(TaskAssignee.task_id.in_(task_ids))
            .order_by(TaskAssignee.is_primary.desc(), User.display_name)
        )
        for task_id, name in assignee_rows.all():
            names.setdefault(int(task_id), []).append(str(name))
    tasks = [
        OverdueTask(
            id=int(task_id),
            key=f"{key_prefix}-{number}",
            title=str(title),
            project_id=int(project_id),
            project_name=str(project_name),
            due_date=cast(date, due_date),
            status_name=str(status_name),
            assignee_names=names.get(int(task_id), []),
        )
        for (
            task_id,
            number,
            title,
            due_date,
            project_id,
            project_name,
            key_prefix,
            status_name,
        ) in rows
    ]
    total = int(overdue_count) if mode == "overdue" else int(upcoming_count)
    return total, OverdueData(
        mode=cast(Any, mode),
        overdue_count=int(overdue_count),
        upcoming_count=int(upcoming_count),
        tasks=tasks,
    )


# --- workload widget ------------------------------------------------------------


def _capacity_for_range(
    weekly_capacity: int, date_from: date | None, date_to: date | None
) -> int | None:
    """Weekly capacity projected over the dashboard's pinned date range.

    A complete range is prorated by calendar days (minimum 1). Without both
    bounds the workload estimate covers every open task (undated ones
    included), so comparing it with a single week of capacity would flag
    almost everyone by construction: report null capacity and no over flag
    instead of a misleading number.
    """
    if date_from is None or date_to is None or date_to < date_from:
        return None
    days = (date_to - date_from).days + 1
    return max(1, round(weekly_capacity * days / 7))


async def _workload_widget(
    db: AsyncSession,
    scope: Select[int],
    filters: DashboardFilters,
    config: dict[str, object],
    workspace_id: int,
) -> tuple[int, list[WorkloadRow]]:
    zone = _zone(filters.timezone)
    today = datetime.now(zone).date()
    open_task = (Task.id.in_(scope), Task.completed_at.is_(None))
    # include_estimate=false reports headcount-style load only: the estimate
    # column is not summed and the row carries null (the unit is the task's
    # own integer estimate, whatever the team means by it).
    include_estimate = bool(config.get("include_estimate", True))
    estimate_sum = (
        func.coalesce(func.sum(Task.estimate), 0) if include_estimate else sql_cast(null(), Integer)
    )
    setting = await db.get(WorkloadSetting, workspace_id)
    default_capacity = (
        int(setting.default_weekly_capacity) if setting is not None else DEFAULT_WEEKLY_CAPACITY
    )
    overrides = {
        int(row.user_id): int(row.weekly_capacity)
        for row in (
            await db.scalars(
                select(WorkloadCapacity).where(WorkloadCapacity.workspace_id == workspace_id)
            )
        ).all()
    }
    rows = await db.execute(
        select(
            TaskAssignee.user_id,
            User.display_name,
            func.count(func.distinct(Task.id)),
            estimate_sum,
            func.count(func.distinct(Task.id)).filter(Task.due_date < today),
            func.min(Task.due_date),
        )
        .select_from(Task)
        .join(TaskAssignee, TaskAssignee.task_id == Task.id)
        .join(User, User.id == TaskAssignee.user_id)
        .where(*open_task)
        .group_by(TaskAssignee.user_id, User.display_name)
    )
    workload: list[WorkloadRow] = []
    for user_id, name, open_tasks, estimate_total, overdue, next_due in rows.all():
        weekly = overrides.get(int(user_id), default_capacity)
        capacity_total = _capacity_for_range(weekly, filters.date_from, filters.date_to)
        workload.append(
            WorkloadRow(
                user_id=int(user_id),
                display_name=str(name),
                open_tasks=int(open_tasks),
                estimate_total=None if estimate_total is None else int(estimate_total),
                overdue_tasks=int(overdue),
                next_due_date=next_due,
                weekly_capacity=weekly,
                capacity_total=capacity_total,
                over_capacity=(
                    include_estimate
                    and estimate_total is not None
                    and capacity_total is not None
                    and int(estimate_total) > capacity_total
                ),
            )
        )
    unassigned = (
        await db.execute(
            select(
                func.count(),
                estimate_sum,
                func.count().filter(Task.due_date < today),
                func.min(Task.due_date),
            ).where(
                *open_task,
                ~exists(select(1).where(TaskAssignee.task_id == Task.id)),
            )
        )
    ).one()
    if int(unassigned[0]) > 0:
        workload.append(
            WorkloadRow(
                user_id=None,
                display_name="Unassigned",
                open_tasks=int(unassigned[0]),
                estimate_total=(None if unassigned[1] is None else int(unassigned[1])),
                overdue_tasks=int(unassigned[2]),
                next_due_date=unassigned[3],
                weekly_capacity=None,
                capacity_total=None,
                over_capacity=False,
            )
        )
    workload.sort(key=lambda item: (-item.open_tasks, item.display_name))
    return sum(item.open_tasks for item in workload), workload


# --- tracked-time widget -------------------------------------------------------


async def _time_widget(
    db: AsyncSession,
    scope: Select[int],
    filters: DashboardFilters,
    config: dict[str, object],
    user: User,
) -> tuple[int, list[TimeRow]]:
    """Tracked time from entries the caller may read (own + admin+ projects).

    Non-admin members only ever see their own entries aggregated, so a shared
    dashboard can never expose another user's private time detail.
    """
    conditions = [
        TimeEntry.project_id.in_(scope),
        Task.deleted_at.is_(None),
        TimeEntry.duration_seconds.is_not(None),
        or_(
            TimeEntry.user_id == user.id,
            TimeEntry.project_id.in_(admin_project_id_select(user)),
        ),
    ]
    if not filters.include_subtasks:
        conditions.append(Task.parent_task_id.is_(None))
    if filters.status_ids:
        conditions.append(Task.status_id.in_(filters.status_ids))
    if filters.priority:
        conditions.append(Task.priority.in_(filters.priority))
    if filters.assignee_ids:
        conditions.append(
            Task.id.in_(
                select(TaskAssignee.task_id).where(TaskAssignee.user_id.in_(filters.assignee_ids))
            )
        )
    if filters.date_from is not None:
        conditions.append(TimeEntry.work_date >= filters.date_from)
    if filters.date_to is not None:
        conditions.append(TimeEntry.work_date <= filters.date_to)
    group = str(config.get("group_by", "user"))
    if group == "project":
        rows = await db.execute(
            select(
                TimeEntry.project_id,
                Project.name,
                func.coalesce(func.sum(TimeEntry.duration_seconds), 0),
                func.count(TimeEntry.id),
            )
            .select_from(TimeEntry)
            .join(Task, Task.id == TimeEntry.task_id)
            .join(Project, Project.id == TimeEntry.project_id)
            .where(*conditions)
            .group_by(TimeEntry.project_id, Project.name)
            .order_by(func.coalesce(func.sum(TimeEntry.duration_seconds), 0).desc(), Project.name)
        )
        result = [
            TimeRow(
                key=str(project_id),
                label=str(name),
                total_seconds=int(seconds or 0),
                entry_count=int(count),
            )
            for project_id, name, seconds, count in rows.all()
        ]
    else:
        rows = await db.execute(
            select(
                TimeEntry.user_id,
                User.display_name,
                func.coalesce(func.sum(TimeEntry.duration_seconds), 0),
                func.count(TimeEntry.id),
            )
            .select_from(TimeEntry)
            .join(Task, Task.id == TimeEntry.task_id)
            .join(User, User.id == TimeEntry.user_id)
            .where(*conditions)
            .group_by(TimeEntry.user_id, User.display_name)
            .order_by(
                func.coalesce(func.sum(TimeEntry.duration_seconds), 0).desc(),
                User.display_name,
            )
        )
        result = [
            TimeRow(
                key=str(user_id),
                label=str(name),
                total_seconds=int(seconds or 0),
                entry_count=int(count),
            )
            for user_id, name, seconds, count in rows.all()
        ]
    return sum(row.total_seconds for row in result), result


# --- widget dispatch -----------------------------------------------------------


async def _compute_count_widget(ctx: WidgetComputeContext) -> None:
    group = str(ctx.config.get("group_by", "status"))
    task_scope = _task_scope(ctx.scope, ctx.filters)
    if group == "status":
        ctx.result.total, ctx.result.buckets = await _count_by_status(ctx.db, task_scope)
    elif group == "assignee":
        ctx.result.total, ctx.result.buckets = await _count_by_assignee(ctx.db, task_scope)
    elif group == "priority":
        ctx.result.total, ctx.result.buckets = await _count_by_priority(ctx.db, task_scope)
    else:
        field = await ctx.db.get(CustomField, cast(int, ctx.config.get("field_id", 0)))
        if field is not None and field.workspace_id == ctx.dashboard.workspace_id:
            ctx.result.total, ctx.result.buckets = await _count_by_field(ctx.db, task_scope, field)
        else:
            ctx.result.total = await _task_total(ctx.db, task_scope)


async def _compute_completion_widget(ctx: WidgetComputeContext) -> None:
    ctx.result.total, ctx.result.completion = await _completion_widget(
        ctx.db,
        _task_scope(ctx.scope, ctx.filters, for_completion=True),
        ctx.filters,
        ctx.config,
    )


async def _compute_overdue_widget(ctx: WidgetComputeContext) -> None:
    ctx.result.total, ctx.result.overdue = await _overdue_widget(
        ctx.db, _task_scope(ctx.scope, ctx.filters), ctx.filters, ctx.config
    )


async def _compute_workload_widget(ctx: WidgetComputeContext) -> None:
    ctx.result.total, ctx.result.workload = await _workload_widget(
        ctx.db,
        _task_scope(ctx.scope, ctx.filters),
        ctx.filters,
        ctx.config,
        ctx.dashboard.workspace_id,
    )


async def _compute_goal_widget(ctx: WidgetComputeContext) -> None:
    # Goal/portfolio widgets honour the dashboard's resolved project scope
    # and task filters (status/assignee/priority/dates/subtasks): the
    # rollup is recomputed over the filtered links.
    goal = await goal_service.goal_widget_data(
        ctx.db,
        ctx.user,
        ctx.dashboard.workspace_id,
        cast(int, ctx.config.get("goal_id", 0)),
        project_scope=ctx.scope,
        task_scope=_task_scope(ctx.scope, ctx.filters),
    )
    ctx.result.goal = goal
    ctx.result.total = goal.progress if goal is not None else None


async def _compute_portfolio_widget(ctx: WidgetComputeContext) -> None:
    portfolio = await goal_service.portfolio_widget_data(
        ctx.db,
        ctx.user,
        ctx.dashboard.workspace_id,
        cast(int, ctx.config.get("portfolio_id", 0)),
        project_scope=ctx.scope,
        task_scope=_task_scope(ctx.scope, ctx.filters),
    )
    ctx.result.portfolio = portfolio
    ctx.result.total = portfolio.completion_percent if portfolio is not None else None


async def _compute_time_widget(ctx: WidgetComputeContext) -> None:
    ctx.result.total, ctx.result.time = await _time_widget(
        ctx.db, ctx.scope, ctx.filters, ctx.config, ctx.user
    )


async def _widget_data(
    db: AsyncSession,
    user: User,
    dashboard: Dashboard,
    widget: DashboardWidget,
    scope: Select[int],
    filters: DashboardFilters,
) -> WidgetDataRead:
    """Evaluate one widget through its registered compute handler."""
    kind = str(widget.kind)
    spec = WIDGET_SPECS.get(kind)
    if spec is None:
        raise _invalid("kind", "Unsupported widget kind.")
    config = dict(widget.config or {})
    if kind in DASHBOARD_WIDGET_KINDS:
        result = WidgetDataRead(widget_id=widget.id, kind=cast(Any, kind), title=widget.title)
    else:
        # A registered extension kind may sit outside the static API vocabulary
        # (test-only registration); WidgetDataRead's literal would reject it.
        result = WidgetDataRead.model_construct(
            widget_id=widget.id, kind=cast(Any, kind), title=widget.title
        )
    await spec.compute(
        WidgetComputeContext(
            db=db,
            user=user,
            dashboard=dashboard,
            widget=widget,
            config=config,
            scope=scope,
            filters=filters,
            result=result,
        )
    )
    return result


def _filters_of(row: Dashboard) -> DashboardFilters:
    return DashboardFilters.model_validate(row.filters or {})


async def dashboard_data(db: AsyncSession, user: User, dashboard_id: int) -> DashboardDataRead:
    """Evaluate every widget of a readable dashboard in one resolved scope."""
    row = await _visible_dashboard(db, user, dashboard_id)
    filters = _filters_of(row)
    project_ids, scope = await _scope_project_ids(db, user, row.workspace_id, filters)
    results = [
        await _widget_data(db, user, row, widget, scope, filters)
        for widget in await _widgets(db, row.id)
    ]
    # Echo the filters with project ids intersected against visibility: a
    # reader must not even learn which other projects the owner pinned.
    visible = set(project_ids)
    echoed = filters.model_copy(
        update={"project_ids": [pid for pid in filters.project_ids if pid in visible]}
    )
    return DashboardDataRead(
        dashboard_id=row.id,
        name=row.name,
        workspace_id=row.workspace_id,
        project_ids=project_ids,
        filters=echoed,
        widgets=results,
        generated_at=utcnow(),
    )


async def widget_data(
    db: AsyncSession, user: User, dashboard_id: int, widget_id: int
) -> WidgetDataRead:
    """Evaluate one widget of a readable dashboard."""
    row = await _visible_dashboard(db, user, dashboard_id)
    widget = await db.scalar(
        select(DashboardWidget).where(
            DashboardWidget.id == widget_id,
            DashboardWidget.dashboard_id == row.id,
        )
    )
    if widget is None:
        raise not_found("Dashboard widget")
    filters = _filters_of(row)
    _project_ids, scope = await _scope_project_ids(db, user, row.workspace_id, filters)
    return await _widget_data(db, user, row, widget, scope, filters)


#: The project dashboard's fixed widget set (ephemeral: nothing is stored).
_DEFAULT_WIDGET_SPECS: tuple[tuple[str, dict[str, object]], ...] = (
    ("count", {"group_by": "status"}),
    ("count", {"group_by": "assignee"}),
    ("count", {"group_by": "priority"}),
    ("completion", {"interval": "day", "window_days": 30}),
    ("overdue", {"mode": "overdue", "horizon_days": 7, "limit": 10}),
    ("workload", {"include_estimate": True}),
    ("time", {"group_by": "user"}),
)


async def project_dashboard(db: AsyncSession, user: User, project_id: int) -> DashboardDataRead:
    """The built-in project dashboard: seven widgets over exactly one project.

    Ephemeral by design: it is the project's default report, not a saved
    dashboard. Visibility is the normal project rule (404 invisible).
    """
    project, _role = await require_project_role(db, user, project_id, "viewer")
    filters = DashboardFilters(project_ids=[project.id])
    project_ids, scope = _project_scope(project.id)
    synthetic = Dashboard(
        workspace_id=project.workspace_id,
        user_id=user.id,
        name=f"{project.name} dashboard",
        filters=filters.model_dump(mode="json"),
    )
    results: list[WidgetDataRead] = []
    for kind, config in _DEFAULT_WIDGET_SPECS:
        widget = DashboardWidget(
            kind=kind,
            title=_default_widget_title(kind, config),
            config=config,
            position_key=initial_key(),
        )
        results.append(await _widget_data(db, user, synthetic, widget, scope, filters))
    return DashboardDataRead(
        dashboard_id=None,
        name=synthetic.name,
        workspace_id=project.workspace_id,
        project_ids=project_ids,
        filters=filters,
        widgets=results,
        generated_at=utcnow(),
    )


# --- CSV export ----------------------------------------------------------------


def _csv_cell(value: str) -> str:
    """Neutralise spreadsheet formula injection in one CSV cell.

    Same OWASP rule as the project export: a cell whose first non-space
    character starts a formula gets a literal-text quote prefix.
    """
    stripped = value.lstrip(" \t\r\n")
    if stripped and stripped[0] in "=+-@|%":
        return "'" + value
    return value


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def _csv(rows: Sequence[Sequence[object]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for row in rows:
        writer.writerow([_csv_cell("" if value is None else str(value)) for value in row])
    return buffer.getvalue()


def _render_count_csv(widget: WidgetDataRead) -> str:
    return _csv([("Group", "Count")] + [(bucket.label, bucket.count) for bucket in widget.buckets])


def _render_completion_csv(widget: WidgetDataRead) -> str:
    return _csv(
        [("Period", "Completed")]
        + [(point.bucket.isoformat(), point.completed) for point in widget.completion]
    )


def _render_overdue_csv(widget: WidgetDataRead) -> str:
    if widget.overdue is None:
        return ""
    rows: list[Sequence[object]] = [
        ("Mode", widget.overdue.mode),
        ("Overdue", widget.overdue.overdue_count),
        ("Upcoming", widget.overdue.upcoming_count),
        (),
        ("Key", "Title", "Project", "Due date", "Status", "Assignees"),
    ]
    rows.extend(
        (
            task.key,
            task.title,
            task.project_name,
            task.due_date.isoformat(),
            task.status_name,
            ", ".join(task.assignee_names),
        )
        for task in widget.overdue.tasks
    )
    return _csv(rows)


def _render_time_csv(widget: WidgetDataRead) -> str:
    return _csv(
        [("Group", "Total seconds", "Hours", "Entries")]
        + [
            (
                row.label,
                row.total_seconds,
                f"{row.total_seconds / 3600:.2f}",
                row.entry_count,
            )
            for row in widget.time
        ]
    )


def _render_workload_csv(widget: WidgetDataRead) -> str:
    return _csv(
        [
            (
                "Assignee",
                "Open tasks",
                "Estimate total",
                "Capacity total",
                "Over capacity",
                "Overdue tasks",
                "Next due date",
            ),
        ]
        + [
            (
                row.display_name,
                row.open_tasks,
                row.estimate_total,
                row.capacity_total,
                _yes_no(row.over_capacity),
                row.overdue_tasks,
                row.next_due_date.isoformat() if row.next_due_date else "",
            )
            for row in widget.workload
        ]
    )


def _render_goal_csv(widget: WidgetDataRead) -> str:
    if widget.goal is None:
        return ""
    goal = widget.goal
    return _csv(
        [
            (
                "Title",
                "Progress %",
                "Status",
                "Owner",
                "Completed",
                "Total",
                "Projects",
                "Tasks",
            ),
            (
                goal.title,
                goal.progress,
                goal.status,
                goal.owner_display_name or "",
                goal.progress_completed,
                goal.progress_total,
                goal.linked_project_count,
                goal.linked_task_count,
            ),
        ]
    )


def _render_portfolio_csv(widget: WidgetDataRead) -> str:
    if widget.portfolio is None:
        return ""
    portfolio = widget.portfolio
    return _csv(
        [
            (
                "Name",
                "Health",
                "Completion %",
                "Projects",
                "Completed",
                "Total",
                "Open",
                "Overdue",
            ),
            (
                portfolio.name,
                portfolio.health,
                portfolio.completion_percent,
                portfolio.project_count,
                portfolio.completed_tasks,
                portfolio.task_count,
                portfolio.open_tasks,
                portfolio.overdue_tasks,
            ),
        ]
    )


def render_widget_csv(widget: WidgetDataRead) -> str:
    """One widget result as CSV (a header plus one row per data point)."""
    spec = WIDGET_SPECS.get(str(widget.kind))
    if spec is None:
        return ""
    return spec.render_csv(widget)


def _csv_header(text: str) -> str:
    """One single-line, formula-neutral section header.

    Dashboard names and widget titles allow internal newlines; a raw
    "# {text}" line would let "x\\n=cmd" start a formula line in the export.
    Collapse every whitespace run (CR, LF, tabs) to one space, prefix the
    section marker and render it as a quoted CSV cell.
    """
    flat = " ".join(str(text).split())
    return _csv([("# " + flat,)]).rstrip("\n")


def render_dashboard_csv(name: str, widgets: Sequence[WidgetDataRead]) -> str:
    """Every widget of one dashboard, one titled section per widget.

    Section headers go through _csv_header: no user-authored text can begin a
    line, so a spreadsheet never evaluates an exported header as a formula.
    """
    sections = [_csv_header(name)]
    for widget in widgets:
        sections.append(_csv_header(widget.title))
        sections.append(render_widget_csv(widget).rstrip("\n"))
    return "\n\n".join(sections) + "\n"


async def project_dashboard_csv(db: AsyncSession, user: User, project_id: int) -> tuple[str, str]:
    """(filename, csv body) for the built-in project report."""
    data = await project_dashboard(db, user, project_id)
    return (
        f"dispatch-project-{project_id}-dashboard.csv",
        render_dashboard_csv(data.name, data.widgets),
    )


async def dashboard_csv(db: AsyncSession, user: User, dashboard_id: int) -> tuple[str, str]:
    """(filename, csv body) for a readable dashboard."""
    data = await dashboard_data(db, user, dashboard_id)
    return f"dispatch-dashboard-{dashboard_id}.csv", render_dashboard_csv(data.name, data.widgets)


async def widget_csv(
    db: AsyncSession, user: User, dashboard_id: int, widget_id: int
) -> tuple[str, str]:
    """(filename, csv body) for one widget of a readable dashboard."""
    widget = await widget_data(db, user, dashboard_id, widget_id)
    return f"dispatch-widget-{widget_id}.csv", render_widget_csv(widget)


# --- built-in widget specifications -------------------------------------------


def _register_builtin_widget_specs() -> None:
    register_widget_spec(
        DashboardWidgetSpec(
            kind="count",
            label="Count",
            config_fields=("group_by", "field_id"),
            default_config={"group_by": "status"},
            validate=_validate_count_config,
            validate_references=_validate_count_references,
            compute=_compute_count_widget,
            default_title=_count_widget_title,
            render_csv=_render_count_csv,
        )
    )
    register_widget_spec(
        DashboardWidgetSpec(
            kind="completion",
            label="Completion",
            config_fields=("interval", "window_days"),
            default_config={"interval": "day", "window_days": 30},
            validate=_validate_completion_config,
            compute=_compute_completion_widget,
            default_title=_constant_title("completion"),
            render_csv=_render_completion_csv,
        )
    )
    register_widget_spec(
        DashboardWidgetSpec(
            kind="overdue",
            label="Overdue",
            config_fields=("mode", "horizon_days", "limit"),
            default_config={"mode": "overdue", "horizon_days": 7, "limit": 10},
            validate=_validate_overdue_config,
            compute=_compute_overdue_widget,
            default_title=_constant_title("overdue"),
            render_csv=_render_overdue_csv,
        )
    )
    register_widget_spec(
        DashboardWidgetSpec(
            kind="workload",
            label="Workload",
            config_fields=("include_estimate",),
            default_config={"include_estimate": True},
            validate=_validate_workload_config,
            compute=_compute_workload_widget,
            default_title=_constant_title("workload"),
            render_csv=_render_workload_csv,
        )
    )
    register_widget_spec(
        DashboardWidgetSpec(
            kind="goal",
            label="Goal progress",
            config_fields=("goal_id",),
            default_config={},
            validate=_validate_goal_config,
            validate_references=_validate_goal_references,
            compute=_compute_goal_widget,
            default_title=_constant_title("goal"),
            render_csv=_render_goal_csv,
        )
    )
    register_widget_spec(
        DashboardWidgetSpec(
            kind="portfolio",
            label="Portfolio health",
            config_fields=("portfolio_id",),
            default_config={},
            validate=_validate_portfolio_config,
            validate_references=_validate_portfolio_references,
            compute=_compute_portfolio_widget,
            default_title=_constant_title("portfolio"),
            render_csv=_render_portfolio_csv,
        )
    )
    register_widget_spec(
        DashboardWidgetSpec(
            kind="time",
            label="Tracked time",
            config_fields=("group_by",),
            default_config={"group_by": "user"},
            validate=_validate_time_config,
            compute=_compute_time_widget,
            default_title=_constant_title("time"),
            render_csv=_render_time_csv,
        )
    )


_register_builtin_widget_specs()
freeze_widget_registry()

"""Automation rule authoring: CRUD, validation, simulation and catalog.

A rule belongs to a project or to a whole workspace (project_id NULL) and is
managed by admins of that scope. Everything a rule stores is validated
against live rows before it is saved -- referenced statuses, users, tags,
custom fields, boards and webhooks -- so a rule can never be enabled while
pointing at something that cannot resolve. Workspace-scoped rules validate
workspace-wide at authoring time and re-validate against the concrete task's
project at run time (the engine module does the latter).

The condition snapshot and evaluation live here too: the engine, the dry-run
endpoint and the tests all score a rule through the same pure matcher.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime
from typing import cast

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, conflict, not_found, validation_error
from app.models import (
    AutomationRule,
    AutomationRun,
    Board,
    CustomField,
    Project,
    ProjectCustomField,
    SchedulerJob,
    Tag,
    Task,
    TaskAssignee,
    TaskStatus,
    TaskTag,
    User,
    WebhookSubscription,
    Workspace,
    utcnow,
)
from app.schemas.automations import (
    AutomationAction,
    AutomationActionPreview,
    AutomationCatalogRead,
    AutomationCondition,
    AutomationConditionResult,
    AutomationConditions,
    AutomationDryRunRead,
    AutomationDryRunRequest,
    AutomationDryRunSample,
    AutomationRuleCreate,
    AutomationRulePatch,
    AutomationRuleRead,
    AutomationRunRead,
    AutomationTriggerConfig,
    automation_rule_read,
    automation_run_read,
)
from app.schemas.common import Items
from app.services.authz import (
    effective_project_role,
    has_role,
    require_project_role,
    require_workspace_role,
    workspace_role_for,
)
from app.services.custom_fields import enabled_fields, task_value_rows
from app.vocabularies import (
    AUTOMATION_ACTION_TYPES,
    AUTOMATION_CONDITION_FIELDS,
    AUTOMATION_OPERATORS,
    AUTOMATION_RUN_STATUSES,
    AUTOMATION_TRIGGERS,
)

logger = logging.getLogger("dispatch.automations")

#: Admin caps. Deliberately constants, not metered billing: a self-hosted
#: deployment owns its limits (roadmap section 1.4 rejects automation caps as
#: a commercial lever) and these only stop one rule set from unbounded growth.
MAX_RULES_PER_PROJECT = 50
MAX_RULES_PER_WORKSPACE = 200
MAX_RULES_GLOBAL = 1000

#: Chain depth: a user event is 0, its first rule reaction 1, at most 3.
MAX_RUN_DEPTH = 3

#: Storm guard: one rule may enqueue at most this many runs per minute.
MAX_RUNS_PER_RULE_PER_MINUTE = 100

#: Default interval for the scheduled trigger and window for due-soon.
DEFAULT_SCHEDULE_INTERVAL_MINUTES = 60
DEFAULT_DUE_WITHIN_DAYS = 1

#: Bounded scan page for time-based triggers (progress comes from dedupe keys).
SCAN_LIMIT = 500


def _invalid(field: str, detail: str, code: str = "invalid_automation") -> AppError:
    return validation_error(code, "Automation rule is invalid.", field, detail)


async def _active_user(db: AsyncSession, user_id: int, field: str) -> User:
    user = await db.get(User, user_id)
    if user is None or user.is_disabled:
        raise _invalid(field, "The referenced user does not exist or is disabled.")
    return user


def _int_set(value: object) -> set[int]:
    """Best-effort integer set from an int, a list, or their string forms."""
    if value is None:
        return set()
    raw = value if isinstance(value, (list, tuple)) else [value]
    out: set[int] = set()
    for item in raw:
        # Tolerate the "1,2" / "1 2" forms a text input or MCP caller sends:
        # silently dropping them made list conditions match nothing.
        parts = str(item).replace(",", " ").split()
        for part in parts:
            try:
                out.add(int(part))
            except ValueError:
                continue
    return out


def _str_set(value: object) -> set[str]:
    if value is None:
        return set()
    raw = value if isinstance(value, (list, tuple)) else [value]
    return {str(item) for item in raw}


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _display(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return ",".join(str(item) for item in value)
    return str(value)


# --- rule reads and scoping ---------------------------------------------------


async def _project_rule(db: AsyncSession, project_id: int, rule_id: int) -> AutomationRule:
    rule = await db.scalar(
        select(AutomationRule).where(
            AutomationRule.id == rule_id, AutomationRule.project_id == project_id
        )
    )
    if rule is None:
        raise not_found("Automation rule")
    return rule


async def _workspace_rule(db: AsyncSession, workspace_id: int, rule_id: int) -> AutomationRule:
    rule = await db.scalar(
        select(AutomationRule).where(
            AutomationRule.id == rule_id,
            AutomationRule.workspace_id == workspace_id,
            AutomationRule.project_id.is_(None),
        )
    )
    if rule is None:
        raise not_found("Automation rule")
    return rule


async def authorize_rule(
    db: AsyncSession, user: User, rule_id: int, minimum: str = "admin"
) -> AutomationRule:
    """Load a rule and enforce admin on its owning scope (404 when invisible)."""
    rule = await db.get(AutomationRule, rule_id)
    if rule is None:
        raise not_found("Automation rule")
    if rule.project_id is not None:
        await require_project_role(db, user, rule.project_id, minimum)
    else:
        await require_workspace_role(db, user, rule.workspace_id, minimum)
    return rule


async def list_project_rules(
    db: AsyncSession, user: User, project_id: int
) -> Items[AutomationRuleRead]:
    """Project rules plus the workspace-wide rules that also apply to it."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    rows = (
        await db.scalars(
            select(AutomationRule)
            .where(
                AutomationRule.workspace_id == project.workspace_id,
                or_(
                    AutomationRule.project_id == project.id,
                    AutomationRule.project_id.is_(None),
                ),
            )
            .order_by(
                AutomationRule.project_id.is_(None),
                AutomationRule.position,
                AutomationRule.id,
            )
        )
    ).all()
    return Items(items=[automation_rule_read(row) for row in rows])


async def get_project_rule(
    db: AsyncSession, user: User, project_id: int, rule_id: int
) -> AutomationRuleRead:
    await require_project_role(db, user, project_id, "admin")
    return automation_rule_read(await _project_rule(db, project_id, rule_id))


async def _next_position(db: AsyncSession, *, workspace_id: int, project_id: int | None) -> int:
    highest = await db.scalar(
        select(func.max(AutomationRule.position)).where(
            AutomationRule.workspace_id == workspace_id,
            (AutomationRule.project_id == project_id)
            if project_id is not None
            else AutomationRule.project_id.is_(None),
        )
    )
    return int(highest or 0) + 1


async def _name_taken(
    db: AsyncSession,
    *,
    workspace_id: int,
    project_id: int | None,
    name: str,
    exclude_id: int | None = None,
) -> bool:
    stmt = select(AutomationRule.id).where(
        AutomationRule.workspace_id == workspace_id,
        func.lower(AutomationRule.name) == name.strip().lower(),
    )
    stmt = (
        stmt.where(AutomationRule.project_id == project_id)
        if project_id is not None
        else stmt.where(AutomationRule.project_id.is_(None))
    )
    if exclude_id is not None:
        stmt = stmt.where(AutomationRule.id != exclude_id)
    return await db.scalar(stmt.limit(1)) is not None


async def _ensure_name_free(
    db: AsyncSession,
    *,
    workspace_id: int,
    project_id: int | None,
    name: str,
    exclude_id: int | None = None,
) -> None:
    if await _name_taken(
        db,
        workspace_id=workspace_id,
        project_id=project_id,
        name=name,
        exclude_id=exclude_id,
    ):
        raise conflict(
            "automation_rule_name_taken",
            "A rule with that name already exists in this scope.",
        )


async def _enforce_caps(db: AsyncSession, *, workspace_id: int, project_id: int | None) -> None:
    # Serialise creates per scope so the count-then-insert cap cannot be
    # exceeded by two concurrent requests; the lock lives to the commit.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:key1, :key2)"),
        # Dedicated namespace (0, "AUTO"): never collides with setup (0,0),
        # scheduler (0,"SCHD"), migrations (0,"MIGR") or task column moves.
        {"key1": 0, "key2": 0x4155544F},
    )
    total = await db.scalar(select(func.count()).select_from(AutomationRule)) or 0
    if total >= MAX_RULES_GLOBAL:
        raise conflict(
            "automation_rule_limit",
            f"The deployment can have at most {MAX_RULES_GLOBAL} automation rules.",
        )
    if project_id is not None:
        scoped = await db.scalar(
            select(func.count())
            .select_from(AutomationRule)
            .where(AutomationRule.project_id == project_id)
        )
        if (scoped or 0) >= MAX_RULES_PER_PROJECT:
            raise conflict(
                "automation_rule_limit",
                f"A project can have at most {MAX_RULES_PER_PROJECT} automation rules.",
            )
    else:
        scoped = await db.scalar(
            select(func.count())
            .select_from(AutomationRule)
            .where(
                AutomationRule.workspace_id == workspace_id,
                AutomationRule.project_id.is_(None),
            )
        )
        if (scoped or 0) >= MAX_RULES_PER_WORKSPACE:
            raise conflict(
                "automation_rule_limit",
                f"A workspace can have at most {MAX_RULES_PER_WORKSPACE} shared rules.",
            )


async def _insert_rule(
    db: AsyncSession,
    user: User,
    *,
    workspace_id: int,
    project_id: int | None,
    name: str,
    description: str | None,
    trigger: str,
    trigger_config: AutomationTriggerConfig,
    conditions: AutomationConditions,
    actions: list[AutomationAction],
    is_enabled: bool,
    run_as_user_id: int | None,
    position: int | None,
) -> AutomationRule:
    await _validate_rule(
        db,
        workspace_id=workspace_id,
        project_id=project_id,
        trigger=cast(str, trigger),
        trigger_config=trigger_config,
        conditions=conditions,
        actions=actions,
        run_as_user_id=run_as_user_id,
    )
    await _enforce_caps(db, workspace_id=workspace_id, project_id=project_id)
    await _ensure_name_free(db, workspace_id=workspace_id, project_id=project_id, name=name)
    rule = AutomationRule(
        workspace_id=workspace_id,
        project_id=project_id,
        name=name,
        description=description,
        trigger=trigger,
        trigger_config=trigger_config.model_dump(mode="json", exclude_none=True),
        conditions=conditions.model_dump(mode="json"),
        actions=[item.model_dump(mode="json", exclude_none=True) for item in actions],
        is_enabled=is_enabled,
        run_as_user_id=run_as_user_id,
        created_by_id=user.id,
        updated_by_id=user.id,
        version=1,
        position=position
        if position is not None
        else await _next_position(db, workspace_id=workspace_id, project_id=project_id),
    )
    db.add(rule)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict(
            "automation_rule_name_taken",
            "A rule with that name already exists in this scope.",
        ) from None
    await db.refresh(rule)
    return rule


async def create_project_rule(
    db: AsyncSession, user: User, project_id: int, payload: AutomationRuleCreate
) -> AutomationRuleRead:
    project, _ = await require_project_role(db, user, project_id, "admin")
    rule = await _insert_rule(
        db,
        user,
        workspace_id=project.workspace_id,
        project_id=project.id,
        name=payload.name,
        description=payload.description,
        trigger=payload.trigger,
        trigger_config=payload.trigger_config,
        conditions=payload.conditions,
        actions=payload.actions,
        is_enabled=payload.is_enabled,
        run_as_user_id=payload.run_as_user_id,
        position=payload.position,
    )
    return automation_rule_read(rule)


async def _update_rule(
    db: AsyncSession, user: User, rule: AutomationRule, payload: AutomationRulePatch
) -> AutomationRuleRead:
    # Row-lock before the version check: the earlier read is only the
    # authorization target, and two editors holding the same version must
    # serialise here (the second sees the bumped version and gets 409).
    locked = await db.scalar(
        select(AutomationRule)
        .where(AutomationRule.id == rule.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise not_found("Automation rule")
    rule = locked
    if payload.version is None or payload.version != rule.version:
        raise AppError(
            "version_conflict",
            f"Version conflict: current version is {rule.version}.",
            409,
            fields={"version": [f"Current version is {rule.version}."]},
        )
    data = payload.model_dump(exclude_unset=True)
    for key in (
        "name",
        "trigger",
        "trigger_config",
        "conditions",
        "actions",
        "is_enabled",
        "position",
    ):
        if key in data and data[key] is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                key,
                "This field cannot be null; omit it to leave it unchanged.",
            )
    trigger = cast(str, data.get("trigger", rule.trigger))
    trigger_config = AutomationTriggerConfig.model_validate(
        data.get("trigger_config", rule.trigger_config)
    )
    conditions = AutomationConditions.model_validate(data.get("conditions", rule.conditions))
    actions = [AutomationAction.model_validate(item) for item in data.get("actions", rule.actions)]
    await _validate_rule(
        db,
        workspace_id=rule.workspace_id,
        project_id=rule.project_id,
        trigger=trigger,
        trigger_config=trigger_config,
        conditions=conditions,
        actions=actions,
        run_as_user_id=data.get("run_as_user_id", rule.run_as_user_id),
    )
    if "name" in data and data["name"] != rule.name:
        await _ensure_name_free(
            db,
            workspace_id=rule.workspace_id,
            project_id=rule.project_id,
            name=str(data["name"]),
            exclude_id=rule.id,
        )
    for key in ("name", "description", "trigger", "is_enabled", "run_as_user_id", "position"):
        if key in data:
            setattr(rule, key, data[key])
    if "trigger_config" in data:
        rule.trigger_config = trigger_config.model_dump(mode="json", exclude_none=True)
    if "conditions" in data:
        rule.conditions = conditions.model_dump(mode="json")
    if "actions" in data:
        rule.actions = [item.model_dump(mode="json", exclude_none=True) for item in actions]
    rule.version += 1
    rule.updated_by_id = user.id
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise conflict(
            "automation_rule_name_taken",
            "A rule with that name already exists in this scope.",
        ) from None
    await db.refresh(rule)
    return automation_rule_read(rule)


async def update_project_rule(
    db: AsyncSession,
    user: User,
    project_id: int,
    rule_id: int,
    payload: AutomationRulePatch,
) -> AutomationRuleRead:
    await require_project_role(db, user, project_id, "admin")
    rule = await _project_rule(db, project_id, rule_id)
    return await _update_rule(db, user, rule, payload)


async def delete_project_rule(
    db: AsyncSession,
    user: User,
    project_id: int,
    rule_id: int,
    *,
    expected_version: int | None = None,
) -> None:
    await require_project_role(db, user, project_id, "admin")
    rule = await _project_rule(db, project_id, rule_id)
    rule = (
        await db.scalar(
            select(AutomationRule)
            .where(AutomationRule.id == rule.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        or rule
    )
    if expected_version is not None and expected_version != rule.version:
        raise conflict(
            "version_conflict",
            f"Version conflict: current version is {rule.version}.",
        )
    await db.delete(rule)
    await db.commit()


async def duplicate_project_rule(
    db: AsyncSession, user: User, project_id: int, rule_id: int
) -> AutomationRuleRead:
    project, _ = await require_project_role(db, user, project_id, "admin")
    source = await _project_rule(db, project_id, rule_id)
    await _enforce_caps(db, workspace_id=project.workspace_id, project_id=project.id)
    base = f"{source.name} (copy)"[:150]
    name = base
    suffix = 2
    while await _name_taken(
        db, workspace_id=project.workspace_id, project_id=project.id, name=name
    ):
        name = f"{base[:145]} {suffix}"
        suffix += 1
    copy = AutomationRule(
        workspace_id=source.workspace_id,
        project_id=source.project_id,
        name=name,
        description=source.description,
        trigger=source.trigger,
        trigger_config=dict(source.trigger_config or {}),
        conditions=dict(source.conditions or {}),
        actions=[dict(item) for item in source.actions or []],
        is_enabled=False,
        run_as_user_id=source.run_as_user_id,
        created_by_id=user.id,
        updated_by_id=user.id,
        version=1,
        position=await _next_position(db, workspace_id=project.workspace_id, project_id=project.id),
    )
    db.add(copy)
    await db.commit()
    await db.refresh(copy)
    return automation_rule_read(copy)


# --- workspace-scoped rules ---------------------------------------------------


async def list_workspace_rules(
    db: AsyncSession, user: User, workspace_id: int
) -> Items[AutomationRuleRead]:
    await require_workspace_role(db, user, workspace_id, "admin")
    rows = (
        await db.scalars(
            select(AutomationRule)
            .where(
                AutomationRule.workspace_id == workspace_id,
                AutomationRule.project_id.is_(None),
            )
            .order_by(AutomationRule.position, AutomationRule.id)
        )
    ).all()
    return Items(items=[automation_rule_read(row) for row in rows])


async def get_workspace_rule(
    db: AsyncSession, user: User, workspace_id: int, rule_id: int
) -> AutomationRuleRead:
    await require_workspace_role(db, user, workspace_id, "admin")
    return automation_rule_read(await _workspace_rule(db, workspace_id, rule_id))


async def create_workspace_rule(
    db: AsyncSession, user: User, workspace_id: int, payload: AutomationRuleCreate
) -> AutomationRuleRead:
    await require_workspace_role(db, user, workspace_id, "admin")
    rule = await _insert_rule(
        db,
        user,
        workspace_id=workspace_id,
        project_id=None,
        name=payload.name,
        description=payload.description,
        trigger=payload.trigger,
        trigger_config=payload.trigger_config,
        conditions=payload.conditions,
        actions=payload.actions,
        is_enabled=payload.is_enabled,
        run_as_user_id=payload.run_as_user_id,
        position=payload.position,
    )
    return automation_rule_read(rule)


async def update_workspace_rule(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    rule_id: int,
    payload: AutomationRulePatch,
) -> AutomationRuleRead:
    await require_workspace_role(db, user, workspace_id, "admin")
    rule = await _workspace_rule(db, workspace_id, rule_id)
    return await _update_rule(db, user, rule, payload)


async def delete_workspace_rule(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    rule_id: int,
    *,
    expected_version: int | None = None,
) -> None:
    await require_workspace_role(db, user, workspace_id, "admin")
    rule = await _workspace_rule(db, workspace_id, rule_id)
    rule = (
        await db.scalar(
            select(AutomationRule)
            .where(AutomationRule.id == rule.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        or rule
    )
    if expected_version is not None and expected_version != rule.version:
        raise conflict(
            "version_conflict",
            f"Version conflict: current version is {rule.version}.",
        )
    await db.delete(rule)
    await db.commit()


# --- validation ---------------------------------------------------------------


_ALLOWED_OPS: dict[str, tuple[str, ...]] = {
    "status": ("eq", "ne", "in", "not_in", "is_empty", "is_not_empty"),
    "category": ("eq", "ne", "in", "not_in"),
    "assignee": ("eq", "ne", "in", "not_in", "is_empty", "is_not_empty"),
    "co_assignee": ("eq", "in", "is_empty", "is_not_empty"),
    "priority": ("eq", "ne", "in", "not_in"),
    "tags": ("contains", "not_contains", "is_empty", "is_not_empty"),
    "custom_field": (
        "eq",
        "ne",
        "in",
        "contains",
        "before",
        "after",
        "is_empty",
        "is_not_empty",
    ),
    "due_date": ("eq", "before", "after", "within_days", "is_empty", "is_not_empty"),
    "start_date": ("eq", "before", "after", "within_days", "is_empty", "is_not_empty"),
    "title": ("eq", "ne", "contains", "not_contains", "is_empty", "is_not_empty"),
    "description": ("eq", "ne", "contains", "not_contains", "is_empty", "is_not_empty"),
}


def _value_required(op: str) -> bool:
    return op not in ("is_empty", "is_not_empty")


async def _status_in_workspace(db: AsyncSession, workspace_id: int, status_id: int) -> bool:
    return (
        await db.scalar(
            select(TaskStatus.id)
            .join(Project, Project.id == TaskStatus.project_id)
            .where(
                TaskStatus.id == status_id,
                Project.workspace_id == workspace_id,
                Project.deleted_at.is_(None),
            )
            .limit(1)
        )
    ) is not None


async def _validate_conditions(
    db: AsyncSession,
    *,
    workspace_id: int,
    project_id: int | None,
    conditions: AutomationConditions,
) -> None:
    for index, cond in enumerate(conditions.items):
        field_path = f"conditions.items.{index}"
        allowed = _ALLOWED_OPS.get(cond.field, ())
        if cond.op not in allowed:
            raise _invalid(
                f"{field_path}.op",
                f"Operator {cond.op!r} is not valid for field {cond.field!r}.",
            )
        if _value_required(cond.op) and cond.value is None:
            raise _invalid(f"{field_path}.value", "This operator needs a value.")
        if cond.field == "custom_field":
            if not cond.key:
                raise _invalid(f"{field_path}.key", "Name the custom field to test.")
            exists = select(CustomField.id).where(CustomField.name == cond.key)
            if project_id is not None:
                exists = exists.where(
                    CustomField.id.in_(
                        select(ProjectCustomField.field_id).where(
                            ProjectCustomField.project_id == project_id
                        )
                    )
                )
            else:
                exists = exists.where(CustomField.workspace_id == workspace_id)
            if await db.scalar(exists.limit(1)) is None:
                raise _invalid(f"{field_path}.key", "That custom field is not available here.")
        if cond.field in ("assignee", "co_assignee"):
            for user_id in sorted(_int_set(cond.value)):
                await _active_user(db, user_id, f"{field_path}.value")
        if cond.field == "status":
            for status_id in sorted(_int_set(cond.value)):
                if project_id is not None:
                    row = await db.get(TaskStatus, status_id)
                    if row is None or row.project_id != project_id:
                        raise _invalid(
                            f"{field_path}.value",
                            "That status does not belong to this project.",
                        )
                elif not await _status_in_workspace(db, workspace_id, status_id):
                    raise _invalid(
                        f"{field_path}.value",
                        "That status does not belong to this workspace.",
                    )
        if cond.field == "tags":
            for tag_id in sorted(_int_set(cond.value)):
                tag = await db.get(Tag, tag_id)
                if tag is None or tag.workspace_id != workspace_id:
                    raise _invalid(
                        f"{field_path}.value", "That tag does not belong to this workspace."
                    )
        if cond.field in ("due_date", "start_date") and _value_required(cond.op):
            if cond.op == "within_days":
                try:
                    days = int(str(cond.value))
                except TypeError, ValueError:
                    raise _invalid(f"{field_path}.value", "Use a non-negative day count.") from None
                if days < 0:
                    raise _invalid(f"{field_path}.value", "Use a non-negative day count.")
            elif _as_date(cond.value) is None:
                raise _invalid(f"{field_path}.value", "Use an ISO date (YYYY-MM-DD).")


async def _validate_action_target(
    db: AsyncSession,
    *,
    workspace_id: int,
    project_id: int | None,
    action: AutomationAction,
    field_path: str,
) -> None:
    kind = action.type
    if kind in ("assign", "add_assignee", "add_watcher"):
        if action.user_id is None:
            raise _invalid(f"{field_path}.user_id", "Choose a user.")
        user = await _active_user(db, action.user_id, f"{field_path}.user_id")
        if project_id is not None:
            project = await db.get(Project, project_id)
            if project is None or await effective_project_role(db, user, project) is None:
                raise _invalid(
                    f"{field_path}.user_id",
                    "The user has no access to this project.",
                )
        elif not has_role(await workspace_role_for(db, user, workspace_id), "viewer"):
            # Guests rank below viewer: a workspace-wide automation must not
            # assign/watch them on projects they were never granted.
            raise _invalid(f"{field_path}.user_id", "The user has no access to this workspace.")
    elif kind == "set_status":
        if action.status_id is None:
            raise _invalid(f"{field_path}.status_id", "Choose a status.")
        if project_id is not None:
            status = await db.get(TaskStatus, action.status_id)
            if status is None or status.project_id != project_id:
                raise _invalid(
                    f"{field_path}.status_id",
                    "That status does not belong to this project.",
                )
        elif not await _status_in_workspace(db, workspace_id, action.status_id):
            raise _invalid(
                f"{field_path}.status_id",
                "That status does not belong to this workspace.",
            )
    elif kind == "set_priority":
        if action.priority is None:
            raise _invalid(f"{field_path}.priority", "Choose a priority.")
    elif kind in ("set_due_date", "set_start_date"):
        if (action.date is None) == (action.date_offset_days is None):
            raise _invalid(field_path, "Set exactly one of date or date_offset_days.")
    elif kind in ("add_tags", "remove_tags"):
        if not action.tag_ids:
            raise _invalid(f"{field_path}.tag_ids", "Choose at least one tag.")
        for tag_id in action.tag_ids:
            tag = await db.get(Tag, tag_id)
            if tag is None or tag.workspace_id != workspace_id:
                raise _invalid(
                    f"{field_path}.tag_ids", "That tag does not belong to this workspace."
                )
    elif kind == "add_comment":
        if not action.comment_body:
            raise _invalid(f"{field_path}.comment_body", "Write the comment body.")
    elif kind == "notify":
        if not action.user_ids:
            raise _invalid(f"{field_path}.user_ids", "Choose at least one recipient.")
        for user_id in action.user_ids:
            await _active_user(db, user_id, f"{field_path}.user_ids")
    elif kind == "create_task":
        if not action.title:
            raise _invalid(f"{field_path}.title", "Write the task title.")
        if action.status_id is not None:
            if project_id is not None:
                status = await db.get(TaskStatus, action.status_id)
                if status is None or status.project_id != project_id:
                    raise _invalid(
                        f"{field_path}.status_id",
                        "That status does not belong to this project.",
                    )
            elif not await _status_in_workspace(db, workspace_id, action.status_id):
                raise _invalid(
                    f"{field_path}.status_id",
                    "That status does not belong to this workspace.",
                )
    elif kind == "call_webhook":
        if action.webhook_id is None:
            raise _invalid(f"{field_path}.webhook_id", "Choose a webhook.")
        subscription = await db.get(WebhookSubscription, action.webhook_id)
        if subscription is None:
            raise _invalid(f"{field_path}.webhook_id", "That webhook does not exist.")
        if project_id is not None:
            if subscription.project_id != project_id:
                raise _invalid(
                    f"{field_path}.webhook_id",
                    "That webhook belongs to another project.",
                )
        else:
            owner = await db.get(Project, subscription.project_id)
            if owner is None or owner.workspace_id != workspace_id:
                raise _invalid(
                    f"{field_path}.webhook_id",
                    "That webhook belongs to another workspace.",
                )
    elif kind == "set_board":
        if action.board_id is None:
            raise _invalid(f"{field_path}.board_id", "Choose a board.")
        board = await db.get(Board, action.board_id)
        if board is None:
            raise _invalid(f"{field_path}.board_id", "That board does not exist.")
        if project_id is not None:
            if board.project_id != project_id:
                raise _invalid(f"{field_path}.board_id", "That board belongs to another project.")
        else:
            owner = await db.get(Project, board.project_id)
            if owner is None or owner.workspace_id != workspace_id:
                raise _invalid(f"{field_path}.board_id", "That board belongs to another workspace.")
    elif kind == "set_custom_field":
        if not action.key:
            raise _invalid(f"{field_path}.key", "Name the custom field.")
        if action.value is None:
            raise _invalid(f"{field_path}.value", "Provide the new value.")
        exists = select(CustomField.id).where(CustomField.name == action.key)
        if project_id is not None:
            exists = exists.where(
                CustomField.id.in_(
                    select(ProjectCustomField.field_id).where(
                        ProjectCustomField.project_id == project_id
                    )
                )
            )
        else:
            exists = exists.where(CustomField.workspace_id == workspace_id)
        if await db.scalar(exists.limit(1)) is None:
            raise _invalid(f"{field_path}.key", "That custom field is not available here.")


async def _validate_rule(
    db: AsyncSession,
    *,
    workspace_id: int,
    project_id: int | None,
    trigger: str,
    trigger_config: AutomationTriggerConfig,
    conditions: AutomationConditions,
    actions: list[AutomationAction],
    run_as_user_id: int | None,
) -> None:
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None or workspace.deleted_at is not None:
        raise not_found("Workspace")
    project: Project | None = None
    if project_id is not None:
        project = await db.get(Project, project_id)
        if project is None or project.deleted_at is not None:
            raise not_found("Project")
    if trigger == "scheduled" and project_id is None:
        raise _invalid(
            "trigger",
            "Scheduled rules must be project-scoped: their actions need a project.",
        )
    if trigger == "scheduled" and trigger_config.interval_minutes is None:
        raise _invalid(
            "trigger_config.interval_minutes",
            "The scheduled trigger needs an interval in minutes.",
        )
    if trigger not in ("scheduled",) and trigger_config.interval_minutes is not None:
        raise _invalid(
            "trigger_config.interval_minutes",
            "Only the scheduled trigger uses an interval.",
        )
    if trigger not in ("task.due_soon",) and trigger_config.due_within_days is not None:
        raise _invalid(
            "trigger_config.due_within_days",
            "Only the due-soon trigger uses a day window.",
        )
    await _validate_conditions(
        db, workspace_id=workspace_id, project_id=project_id, conditions=conditions
    )
    if not actions:
        raise _invalid("actions", "Add at least one action.")
    for index, action in enumerate(actions):
        await _validate_action_target(
            db,
            workspace_id=workspace_id,
            project_id=project_id,
            action=action,
            field_path=f"actions.{index}",
        )
    if run_as_user_id is not None:
        actor = await _active_user(db, run_as_user_id, "run_as_user_id")
        if project is not None:
            role = await effective_project_role(db, actor, project)
            if role is None or not has_role(role, "member"):
                raise _invalid("run_as_user_id", "The user cannot write in this project.")
        else:
            role = await workspace_role_for(db, actor, workspace_id)
            if role is None or not has_role(role, "member"):
                raise _invalid("run_as_user_id", "The user is not a member of this workspace.")


# --- condition snapshots and matching -----------------------------------------


@dataclass(slots=True)
class TaskSnapshot:
    """The fields a condition can read, from a live task or a dry-run sample."""

    title: str = ""
    description: str = ""
    status_id: int | None = None
    status_name: str | None = None
    category: str | None = None
    priority: str = "none"
    assignee_ids: list[int] = dataclass_field(default_factory=list)
    tag_ids: list[int] = dataclass_field(default_factory=list)
    custom_fields: dict[str, object] = dataclass_field(default_factory=dict)
    due_date: date | None = None
    start_date: date | None = None


async def snapshot_from_task(db: AsyncSession, task: Task) -> TaskSnapshot:
    status = await db.get(TaskStatus, task.status_id)
    assignees = (
        await db.execute(
            select(TaskAssignee.user_id, TaskAssignee.is_primary)
            .where(TaskAssignee.task_id == task.id)
            .order_by(TaskAssignee.is_primary.desc(), TaskAssignee.user_id)
        )
    ).all()
    assignee_ids = [int(user_id) for user_id, _primary in assignees]
    if task.assignee_id is not None:
        if task.assignee_id in assignee_ids:
            assignee_ids.remove(task.assignee_id)
        assignee_ids.insert(0, task.assignee_id)
    tag_ids = list(
        (await db.scalars(select(TaskTag.tag_id).where(TaskTag.task_id == task.id))).all()
    )
    custom: dict[str, object] = {}
    fields = await enabled_fields(db, task.project_id)
    values = await task_value_rows(db, task.id)
    for entry in fields:
        row = values.get(entry.field.id)
        if row is not None:
            custom[entry.field.name] = row.value_json
        elif task.custom_fields and entry.field.name in task.custom_fields:
            custom[entry.field.name] = task.custom_fields[entry.field.name]
    return TaskSnapshot(
        title=task.title,
        description=task.description_text or "",
        status_id=task.status_id if status is not None else None,
        status_name=status.name if status is not None else None,
        category=status.category if status is not None else None,
        priority=task.priority,
        assignee_ids=assignee_ids,
        tag_ids=[int(tag_id) for tag_id in tag_ids],
        custom_fields=custom,
        due_date=task.due_date,
        start_date=task.start_date,
    )


async def snapshot_from_sample(
    db: AsyncSession, project: Project, sample: AutomationDryRunSample
) -> TaskSnapshot:
    status: TaskStatus | None = None
    if sample.status_id is not None:
        status = await db.get(TaskStatus, sample.status_id)
        if status is None or status.project_id != project.id:
            raise _invalid("sample.status_id", "That status does not belong to this project.")
    else:
        status = await db.scalar(
            select(TaskStatus)
            .where(TaskStatus.project_id == project.id)
            .order_by(TaskStatus.is_default.desc(), TaskStatus.id)
            .limit(1)
        )
    custom: dict[str, object] = {}
    for entry in await enabled_fields(db, project.id):
        if entry.field.name in sample.custom_fields:
            custom[entry.field.name] = sample.custom_fields[entry.field.name]
    return TaskSnapshot(
        title=sample.title or "",
        description=sample.description or "",
        status_id=status.id if status is not None else None,
        status_name=status.name if status is not None else None,
        category=status.category if status is not None else None,
        priority=sample.priority or "none",
        assignee_ids=list(sample.assignee_ids),
        tag_ids=list(sample.tag_ids),
        custom_fields=custom,
        due_date=sample.due_date,
        start_date=sample.start_date,
    )


def _match_id(actual: set[int], op: str, expected: set[int]) -> bool:
    if op == "is_empty":
        return not actual
    if op == "is_not_empty":
        return bool(actual)
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "in":
        return bool(actual & expected)
    if op == "not_in":
        return not (actual & expected)
    return False


def _match_scalar(actual: str | None, op: str, expected: object) -> bool:
    values = _str_set(expected)
    if op == "is_empty":
        return not actual
    if op == "is_not_empty":
        return bool(actual)
    if op == "eq":
        return actual is not None and actual in values
    if op == "ne":
        return actual is None or actual not in values
    if op == "in":
        return actual is not None and actual in values
    if op == "not_in":
        return actual is None or actual not in values
    if op == "contains":
        return str(expected).casefold() in (actual or "").casefold()
    if op == "not_contains":
        return str(expected).casefold() not in (actual or "").casefold()
    return False


def _match_text(actual: str, op: str, expected: object) -> bool:
    text = (actual or "").casefold()
    needle = str(expected).casefold() if expected is not None else ""
    if op == "is_empty":
        return not text
    if op == "is_not_empty":
        return bool(text)
    if op == "eq":
        return text == needle
    if op == "ne":
        return text != needle
    if op == "contains":
        return needle in text
    if op == "not_contains":
        return needle not in text
    return False


def _match_date(actual: date | None, op: str, expected: object, today: date) -> bool:
    if op == "is_empty":
        return actual is None
    if op == "is_not_empty":
        return actual is not None
    if actual is None:
        return False
    if op == "within_days":
        try:
            window = int(str(expected))
        except TypeError, ValueError:
            return False
        return 0 <= (actual - today).days <= window
    target = _as_date(expected)
    if target is None:
        return False
    if op == "eq":
        return actual == target
    if op == "before":
        return actual < target
    if op == "after":
        return actual > target
    return False


def _match_condition(
    cond: AutomationCondition, snapshot: TaskSnapshot, today: date
) -> tuple[bool, str | None]:
    field = cond.field
    op = cond.op
    value = cond.value
    if field == "status":
        actual: object = snapshot.status_id
        expected: object = value
        return (
            _match_id(_int_set(actual), op, _int_set(expected)),
            _display(actual),
        )
    if field == "category":
        return (
            _match_scalar(snapshot.category, op, value),
            _display(snapshot.category),
        )
    if field == "assignee":
        primary = snapshot.assignee_ids[0] if snapshot.assignee_ids else None
        return (
            _match_id(_int_set(primary), op, _int_set(value)),
            _display(primary),
        )
    if field == "co_assignee":
        rest = snapshot.assignee_ids[1:]
        return (
            _match_id(set(rest), op, _int_set(value)),
            _display(rest),
        )
    if field == "priority":
        return (
            _match_scalar(snapshot.priority, op, value),
            _display(snapshot.priority),
        )
    if field == "tags":
        actual_tags = set(snapshot.tag_ids)
        expected_tags = _int_set(value)
        if op == "is_empty":
            matched = not actual_tags
        elif op == "is_not_empty":
            matched = bool(actual_tags)
        elif op == "contains":
            matched = bool(actual_tags & expected_tags)
        elif op == "not_contains":
            matched = not (actual_tags & expected_tags)
        else:
            matched = False
        return matched, _display(sorted(actual_tags))
    if field == "custom_field":
        actual_value = snapshot.custom_fields.get(cond.key or "")
        if op in ("is_empty", "is_not_empty"):
            empty = actual_value in (None, "", [], {})
            return (empty if op == "is_empty" else not empty), _display(actual_value)
        if op in ("before", "after"):
            actual_date = _as_date(actual_value)
            return (
                _match_date(actual_date, op, value, today),
                _display(actual_value),
            )
        if isinstance(actual_value, (int, float)) or isinstance(value, (int, float)):
            try:
                matched = float(str(actual_value)) == float(str(value))
                if op == "ne":
                    matched = not matched
                if op == "in":
                    matched = float(str(actual_value)) in {
                        float(str(item)) for item in _str_set(value)
                    }
                return matched, _display(actual_value)
            except TypeError, ValueError:
                pass
        if isinstance(actual_value, list):
            return (
                bool(set(map(str, actual_value)) & _str_set(value)),
                _display(actual_value),
            )
        return (
            _match_scalar(None if actual_value is None else str(actual_value), op, value),
            _display(actual_value),
        )
    if field in ("due_date", "start_date"):
        actual_date = snapshot.due_date if field == "due_date" else snapshot.start_date
        return (_match_date(actual_date, op, value, today), _display(actual_date))
    if field == "title":
        return (_match_text(snapshot.title, op, value), snapshot.title or None)
    if field == "description":
        return (
            _match_text(snapshot.description, op, value),
            (snapshot.description or None),
        )
    return False, None


async def evaluate_conditions(
    rule: AutomationRule,
    snapshot: TaskSnapshot,
    *,
    today: date | None = None,
) -> tuple[bool, list[AutomationConditionResult]]:
    """Score a rule's conditions against a snapshot (pure, shared by engine)."""
    conditions = AutomationConditions.model_validate(rule.conditions or {})
    moment = today or utcnow().date()
    results: list[AutomationConditionResult] = []
    for index, cond in enumerate(conditions.items):
        matched, actual = _match_condition(cond, snapshot, moment)
        results.append(
            AutomationConditionResult(
                index=index,
                field=cond.field,
                op=cond.op,
                matched=matched,
                actual=actual,
            )
        )
    if not results:
        return True, results
    if conditions.match == "any":
        return any(item.matched for item in results), results
    return all(item.matched for item in results), results


# --- run log and manual execution ---------------------------------------------


def _enqueue_job_for_run(db: AsyncSession, run: AutomationRun) -> None:
    db.add(
        SchedulerJob(
            kind="automation.run",
            status="pending",
            run_at=utcnow(),
            payload={"run_id": run.id},
            idempotency_key=f"automation.run:{run.id}:{run.attempt}",
            attempts=0,
            max_attempts=3,
        )
    )


async def list_rule_runs(
    db: AsyncSession,
    user: User,
    rule_id: int,
    *,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> Items[AutomationRunRead]:
    await authorize_rule(db, user, rule_id, "admin")
    stmt = select(AutomationRun).where(AutomationRun.rule_id == rule_id)
    if status is not None:
        stmt = stmt.where(AutomationRun.status == status)
    rows = (
        await db.scalars(
            stmt.order_by(AutomationRun.id.desc())
            .limit(min(max(limit, 1), 200))
            .offset(max(offset, 0))
        )
    ).all()
    return Items(items=[automation_run_read(row) for row in rows])


async def get_rule_run(
    db: AsyncSession, user: User, rule_id: int, run_id: int
) -> AutomationRunRead:
    await authorize_rule(db, user, rule_id, "admin")
    run = await db.scalar(
        select(AutomationRun).where(AutomationRun.id == run_id, AutomationRun.rule_id == rule_id)
    )
    if run is None:
        raise not_found("Automation run")
    return automation_run_read(run)


async def _task_in_rule_scope(
    db: AsyncSession, user: User, rule: AutomationRule, task_id: int
) -> Task:
    """Resolve a task for a rule: visible (404) and inside its scope (422).

    Project rules accept only their own project; workspace-wide rules accept
    only tasks in their workspace. A task the caller cannot see is 404, never a
    scope hint.
    """
    task = await db.get(Task, task_id)
    if task is None or task.deleted_at is not None:
        raise not_found("Task")
    await require_project_role(db, user, task.project_id, "viewer")
    if rule.project_id is not None:
        if task.project_id != rule.project_id:
            raise _invalid("task_id", "That task belongs to another project.")
    elif task.workspace_id != rule.workspace_id:
        raise _invalid("task_id", "That task belongs to another workspace.")
    return task


async def run_rule_now(
    db: AsyncSession,
    user: User,
    rule_id: int,
    *,
    task_id: int | None = None,
) -> AutomationRunRead:
    """Queue one manual run (executed by the scheduler like any other)."""
    rule = await authorize_rule(db, user, rule_id, "admin")
    if task_id is not None:
        await _task_in_rule_scope(db, user, rule, task_id)
    run = AutomationRun(
        rule_id=rule.id,
        rule_version=rule.version,
        trigger=rule.trigger,
        source="manual",
        task_id=task_id,
        # The effective run actor is resolved by the engine and persisted when
        # the run executes; the requester is not necessarily who it acts as.
        actor_id=None,
        depth=0,
        status="pending",
        attempt=0,
    )
    db.add(run)
    await db.flush()
    _enqueue_job_for_run(db, run)
    await db.commit()
    await db.refresh(run)
    return automation_run_read(run)


async def retry_rule_run(
    db: AsyncSession, user: User, rule_id: int, run_id: int
) -> AutomationRunRead:
    """Requeue a finished run; the attempt counter keeps job keys unique."""
    await authorize_rule(db, user, rule_id, "admin")
    run = await db.scalar(
        select(AutomationRun)
        .where(AutomationRun.id == run_id, AutomationRun.rule_id == rule_id)
        .with_for_update()
    )
    if run is None:
        raise not_found("Automation run")
    if run.status in ("pending", "running"):
        # A run whose scheduler job already dead-lettered is not "in
        # progress": it is stuck, and an admin must be able to recover it.
        job = await db.scalar(
            select(SchedulerJob)
            .where(
                SchedulerJob.kind == "automation.run",
                SchedulerJob.payload["run_id"].astext == str(run.id),
            )
            .order_by(SchedulerJob.id.desc())
            .limit(1)
        )
        if job is None or job.status != "dead_letter":
            raise conflict("automation_run_active", "This run is still in progress.")
    run.attempt += 1
    run.status = "pending"
    run.error = None
    run.actions = []
    # The next execution resolves its own actor; a stale id from a prior
    # attempt must never label a skipped run.
    run.actor_id = None
    run.started_at = None
    run.finished_at = None
    run.duration_ms = None
    _enqueue_job_for_run(db, run)
    await db.commit()
    await db.refresh(run)
    return automation_run_read(run)


# --- dry run and catalog -----------------------------------------------------


async def _preview_actions(
    db: AsyncSession,
    rule: AutomationRule,
    *,
    project: Project | None,
    task: Task | None,
) -> list[AutomationActionPreview]:
    previews: list[AutomationActionPreview] = []
    workspace_id = rule.workspace_id
    project_id = task.project_id if task is not None else (project.id if project else None)
    for index, raw in enumerate(rule.actions or []):
        action = AutomationAction.model_validate(raw)
        if task is None and action.type not in ("create_task", "call_webhook"):
            previews.append(
                AutomationActionPreview(
                    index=index,
                    type=action.type,
                    valid=False,
                    detail="Needs a task context.",
                )
            )
            continue
        if action.type == "create_task" and action.subtask and task is None:
            previews.append(
                AutomationActionPreview(
                    index=index,
                    type=action.type,
                    valid=False,
                    detail="A subtask action needs a parent task.",
                )
            )
            continue
        try:
            await _validate_action_target(
                db,
                workspace_id=workspace_id,
                project_id=project_id,
                action=action,
                field_path=f"actions.{index}",
            )
        except AppError as exc:
            previews.append(
                AutomationActionPreview(
                    index=index,
                    type=action.type,
                    valid=False,
                    detail=exc.message if not exc.fields else next(iter(exc.fields.values()))[0],
                )
            )
        else:
            previews.append(AutomationActionPreview(index=index, type=action.type, valid=True))
    return previews


async def dry_run_rule(
    db: AsyncSession,
    user: User,
    rule_id: int,
    payload: AutomationDryRunRequest,
) -> AutomationDryRunRead:
    """Simulate a rule: score conditions and validate the action plan."""
    rule = await authorize_rule(db, user, rule_id, "admin")
    task: Task | None = None
    project: Project | None = None
    if payload.task_id is not None:
        task = await _task_in_rule_scope(db, user, rule, payload.task_id)
        project, _ = await require_project_role(db, user, task.project_id, "viewer")
    elif rule.project_id is not None:
        project = await db.get(Project, rule.project_id)
    if project is None:
        raise _invalid(
            "task_id",
            "Workspace-scoped rules need a task to simulate against.",
        )
    if task is not None:
        snapshot = await snapshot_from_task(db, task)
    else:
        sample = payload.sample or AutomationDryRunSample()
        snapshot = await snapshot_from_sample(db, project, sample)
    matched, results = await evaluate_conditions(rule, snapshot)
    score = sum(1 for item in results if item.matched) / len(results) if results else 1.0
    actions = await _preview_actions(db, rule, project=project, task=task)
    return AutomationDryRunRead(
        rule_id=rule.id,
        matched=matched,
        score=round(score, 4),
        conditions=results,
        actions=actions,
    )


def automation_catalog() -> AutomationCatalogRead:
    return AutomationCatalogRead(
        triggers=list(AUTOMATION_TRIGGERS),
        condition_fields=list(AUTOMATION_CONDITION_FIELDS),
        operators=list(AUTOMATION_OPERATORS),
        action_types=list(AUTOMATION_ACTION_TYPES),
        run_statuses=list(AUTOMATION_RUN_STATUSES),
    )

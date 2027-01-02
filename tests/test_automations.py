"""Automation rules (EAB-91): API, engine, triggers, loops, permissions."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.errors import AppError
from app.events import ActivityEvent
from app.models import (
    ActivityEvent as ActivityEventRow,
)
from app.models import (
    AutomationRule,
    AutomationRun,
    Board,
    Comment,
    Notification,
    Project,
    ProjectTaskSequence,
    SchedulerJob,
    Tag,
    Task,
    TaskRecurrence,
    TaskRelation,
    TaskStatus,
    TaskTag,
    User,
    WebhookDelivery,
    WebhookSubscription,
    Workspace,
    utcnow,
)
from app.retention import purge_automation_runs
from app.scheduler import run_one_job
from app.schemas.automations import AutomationDryRunRequest, AutomationRulePatch
from app.services.automation_engine import (
    handle_automation_run,
    mark_run_dead_letter,
    scan_automation_triggers,
    triggers_for_event,
)
from app.services.automations import (
    TaskSnapshot,
    dry_run_rule,
    evaluate_conditions,
    retry_rule_run,
    run_rule_now,
    update_project_rule,
)
from app.vocabularies import (
    AUTOMATION_ACTION_TYPES,
    AUTOMATION_CONDITION_FIELDS,
    AUTOMATION_OPERATORS,
    AUTOMATION_RUN_STATUSES,
    AUTOMATION_TRIGGERS,
)
from tests.api_helpers import (
    add_project_member,
    add_workspace_member,
    create_seeded_project,
    create_user,
    create_workspace,
)


@dataclass
class Team:
    admin: User
    member: User
    viewer: User
    outsider: User
    workspace: Workspace
    project: Project
    board: Board
    todo: TaskStatus
    doing: TaskStatus
    done: TaskStatus
    tag: Tag


@pytest.fixture
async def team(db_session: AsyncSession) -> Team:
    admin = await create_user(db_session, "automation-admin")
    member = await create_user(db_session, "automation-member")
    viewer = await create_user(db_session, "automation-viewer")
    outsider = await create_user(db_session, "automation-outsider")
    workspace = await create_workspace(db_session, name="Automation WS")
    await add_workspace_member(db_session, workspace, admin, "owner")
    await add_workspace_member(db_session, workspace, member, "member")
    await add_workspace_member(db_session, workspace, viewer, "member")
    project, board, todo, doing, done = await create_seeded_project(
        db_session, workspace, name="Automation Project", key_prefix="AUT"
    )
    await add_project_member(db_session, project, member, "member")
    await add_project_member(db_session, project, viewer, "viewer")
    tag = Tag(workspace_id=workspace.id, name="automation-tag")
    db_session.add(tag)
    await db_session.commit()
    return Team(
        admin=admin,
        member=member,
        viewer=viewer,
        outsider=outsider,
        workspace=workspace,
        project=project,
        board=board,
        todo=todo,
        doing=doing,
        done=done,
        tag=tag,
    )


def rule_payload(
    *,
    name: str = "My rule",
    trigger: str = "task.created",
    trigger_config: dict[str, object] | None = None,
    conditions: dict[str, object] | None = None,
    actions: list[dict[str, object]] | None = None,
    run_as_user_id: int | None = None,
) -> dict[str, object]:
    return {
        "name": name,
        "trigger": trigger,
        "trigger_config": trigger_config or {},
        "conditions": conditions or {"match": "all", "items": []},
        "actions": actions or [{"type": "set_priority", "priority": "high"}],
        "run_as_user_id": run_as_user_id,
    }


async def create_rule(client: httpx.AsyncClient, project: Project, **kwargs: object) -> dict:
    response = await client.post(
        f"/api/v1/projects/{project.id}/automation-rules",
        json=rule_payload(**kwargs),  # type: ignore[arg-type]
    )
    assert response.status_code == 201, response.text
    return response.json()


async def drain_jobs(
    session_factory: async_sessionmaker[AsyncSession], limit: int = 20
) -> list[str]:
    outcomes: list[str] = []
    for _ in range(limit):
        outcome = await run_one_job(session_factory, now=utcnow())
        if outcome is None:
            break
        outcomes.append(outcome[0])
    return outcomes


def test_triggers_for_event_mapping() -> None:
    moved = ActivityEvent(activity_id=1, verb="task.moved")
    assert triggers_for_event(moved) == ("task.status_changed",)
    created = ActivityEvent(activity_id=2, verb="task.created")
    assert triggers_for_event(created) == ("task.created",)
    commented = ActivityEvent(activity_id=3, verb="comment.added")
    assert triggers_for_event(commented) == ("comment.added",)
    changed = ActivityEvent(
        activity_id=4,
        verb="task.field_changed",
        changes={"status_id": {"from": 1, "to": 2}},
    )
    assert triggers_for_event(changed) == ("task.updated", "task.status_changed")
    assert triggers_for_event(ActivityEvent(activity_id=5, verb="automation.rule_fired")) == ()


async def test_automation_catalog_endpoint_returns_vocabulary_and_specs(
    team: Team, authed_client
) -> None:
    async with authed_client(team.admin) as client:
        response = await client.get("/api/v1/automation-catalog")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["triggers"] == list(AUTOMATION_TRIGGERS)
    assert body["condition_fields"] == list(AUTOMATION_CONDITION_FIELDS)
    assert body["operators"] == list(AUTOMATION_OPERATORS)
    assert body["action_types"] == list(AUTOMATION_ACTION_TYPES)
    assert body["run_statuses"] == list(AUTOMATION_RUN_STATUSES)
    assert body["trigger_specs"][0] == {
        "trigger": "task.created",
        "label": "Task created",
        "hint": "A task is created in the project.",
        "config_fields": [],
        "requires_project": False,
        "time_based": False,
    }
    assert body["trigger_specs"][-1]["trigger"] == "scheduled"
    assert body["trigger_specs"][-1]["requires_project"] is True
    assert body["trigger_specs"][-1]["config_fields"] == ["interval_minutes"]
    assert body["condition_specs"][0] == {
        "field": "status",
        "label": "Status",
        "operators": ["eq", "ne", "in", "not_in", "is_empty", "is_not_empty"],
        "requires_key": False,
    }
    assert body["operator_specs"][0] == {"op": "eq", "label": "is", "needs_value": True}
    assert body["operator_specs"][6] == {
        "op": "is_empty",
        "label": "is empty",
        "needs_value": False,
    }
    assert body["action_specs"][0] == {
        "type": "assign",
        "label": "Assign (replace assignees)",
        "capability": "task",
        "needs_task": True,
        "config_fields": ["user_id"],
    }
    assert body["action_specs"][11]["type"] == "create_task"
    assert body["action_specs"][11]["needs_task"] is False


async def test_condition_matching_all_any_and_custom_field() -> None:
    rule = AutomationRule(
        conditions={
            "match": "any",
            "items": [
                {"field": "priority", "op": "eq", "value": "high"},
                {"field": "tags", "op": "contains", "value": [7]},
                {"field": "custom_field", "key": "Risk", "op": "eq", "value": "high"},
            ],
        }
    )
    snapshot = TaskSnapshot(
        priority="low",
        tag_ids=[7],
        custom_fields={"Risk": "low"},
        status_id=3,
        category="todo",
    )
    matched, results = await evaluate_conditions(rule, snapshot)
    assert matched is True
    assert [item.matched for item in results] == [False, True, False]

    rule.conditions = {
        "match": "all",
        "items": [{"field": "title", "op": "contains", "value": "bug"}],
    }
    snapshot.title = "Fix bug"
    matched, _ = await evaluate_conditions(rule, snapshot)
    assert matched is True


async def test_rule_crud_version_conflict_and_permissions(team: Team, authed_client) -> None:
    async with authed_client(team.admin) as client:
        rule = await create_rule(
            client,
            team.project,
            name="Created tasks",
            conditions={
                "match": "all",
                "items": [{"field": "status", "op": "eq", "value": team.todo.id}],
            },
            actions=[{"type": "set_priority", "priority": "urgent"}],
        )
        assert rule["version"] == 1
        assert rule["project_id"] == team.project.id
        fetched = await client.get(
            f"/api/v1/projects/{team.project.id}/automation-rules/{rule['id']}"
        )
        assert fetched.status_code == 200, fetched.text
        assert fetched.json()["name"] == "Created tasks"
        listed = await client.get(f"/api/v1/projects/{team.project.id}/automation-rules")
        assert listed.status_code == 200
        assert [item["id"] for item in listed.json()["items"]] == [rule["id"]]
        patched = await client.patch(
            f"/api/v1/projects/{team.project.id}/automation-rules/{rule['id']}",
            json={"name": "Renamed", "version": 1},
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["version"] == 2
        stale = await client.patch(
            f"/api/v1/projects/{team.project.id}/automation-rules/{rule['id']}",
            json={"name": "Stale", "version": 1},
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "version_conflict"
        copied = await client.post(
            f"/api/v1/projects/{team.project.id}/automation-rules/{rule['id']}/duplicate"
        )
        assert copied.status_code == 201
        assert copied.json()["is_enabled"] is False
        deleted = await client.delete(
            f"/api/v1/projects/{team.project.id}/automation-rules/{rule['id']}?version=2"
        )
        assert deleted.status_code == 204

    async with authed_client(team.member) as member_client:
        denied = await member_client.get(f"/api/v1/projects/{team.project.id}/automation-rules")
        assert denied.status_code == 403

    async with authed_client(team.viewer) as viewer_client:
        denied = await viewer_client.post(
            f"/api/v1/projects/{team.project.id}/automation-rules",
            json=rule_payload(),
        )
        assert denied.status_code == 403

    async with authed_client(team.outsider) as outsider_client:
        hidden = await outsider_client.get(f"/api/v1/projects/{team.project.id}/automation-rules")
        assert hidden.status_code == 404


async def test_rule_validation_rejects_foreign_status_and_user(
    team: Team, authed_client, db_session: AsyncSession
) -> None:
    other_workspace = await create_workspace(db_session, name="Other WS")
    other_project, _board, other_todo, _doing, _done = await create_seeded_project(
        db_session, other_workspace, name="Other", key_prefix="OTH"
    )
    async with authed_client(team.admin) as client:
        bad_status = await client.post(
            f"/api/v1/projects/{team.project.id}/automation-rules",
            json=rule_payload(actions=[{"type": "set_status", "status_id": other_todo.id}]),
        )
        assert bad_status.status_code == 422
        assert bad_status.json()["code"] == "invalid_automation"

        bad_user = await client.post(
            f"/api/v1/projects/{team.project.id}/automation-rules",
            json=rule_payload(actions=[{"type": "assign", "user_id": team.outsider.id}]),
        )
        assert bad_user.status_code == 422

        unknown_action_field = await client.post(
            f"/api/v1/projects/{team.project.id}/automation-rules",
            json=rule_payload(actions=[{"type": "set_priority", "priority": "high", "typo": 1}]),
        )
        assert unknown_action_field.status_code == 422


async def test_project_rule_caps(
    team: Team, authed_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.services.automations.MAX_RULES_PER_PROJECT", 1)
    async with authed_client(team.admin) as client:
        await create_rule(client, team.project, name="First")
        second = await client.post(
            f"/api/v1/projects/{team.project.id}/automation-rules",
            json=rule_payload(name="Second"),
        )
        assert second.status_code == 409
        assert second.json()["code"] == "automation_rule_limit"


async def test_dry_run_scores_conditions_and_previews_actions(
    team: Team, authed_client, db_session: AsyncSession
) -> None:
    high = Task(
        project_id=team.project.id,
        workspace_id=team.workspace.id,
        status_id=team.todo.id,
        task_number=1,
        title="High priority",
        creator_id=team.admin.id,
        position_key="a0",
        priority="high",
    )
    low = Task(
        project_id=team.project.id,
        workspace_id=team.workspace.id,
        status_id=team.todo.id,
        task_number=2,
        title="Low priority",
        creator_id=team.admin.id,
        position_key="a1",
        priority="low",
    )
    db_session.add_all([high, low])
    await db_session.commit()
    async with authed_client(team.admin) as client:
        rule = await create_rule(
            client,
            team.project,
            conditions={
                "match": "all",
                "items": [{"field": "priority", "op": "eq", "value": "high"}],
            },
            actions=[{"type": "set_priority", "priority": "urgent"}],
        )
        matched = await client.post(
            f"/api/v1/automation-rules/{rule['id']}/dry-run",
            json={"task_id": high.id},
        )
        assert matched.status_code == 200, matched.text
        body = matched.json()
        assert body["matched"] is True
        assert body["score"] == 1.0
        assert body["actions"][0]["valid"] is True
        unmatched = await client.post(
            f"/api/v1/automation-rules/{rule['id']}/dry-run",
            json={"task_id": low.id},
        )
        assert unmatched.json()["matched"] is False
        assert unmatched.json()["score"] == 0.0


async def test_activity_trigger_executes_actions_end_to_end(
    team: Team,
    app,
    authed_client,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app.state.session_factory = session_factory
    async with session_factory() as db:
        subscription = WebhookSubscription(
            project_id=team.project.id,
            url="https://example.com/hook",
            secret_ciphertext="ciphertext",
            event_types=["automation.rule_fired"],
            is_active=True,
            created_by_id=team.admin.id,
        )
        db.add(subscription)
        await db.commit()
        subscription_id = subscription.id
    async with authed_client(team.admin) as client:
        rule = await create_rule(
            client,
            team.project,
            name="On create",
            actions=[
                {"type": "set_priority", "priority": "urgent"},
                {"type": "assign", "user_id": team.member.id},
                {"type": "add_tags", "tag_ids": [team.tag.id]},
                {"type": "add_comment", "comment_body": "Automated hello"},
                {"type": "create_task", "title": "Follow up {task.key}", "subtask": True},
                {"type": "call_webhook", "webhook_id": subscription_id},
            ],
        )
        created = await client.post(
            f"/api/v1/projects/{team.project.id}/tasks", json={"title": "Trigger me"}
        )
        assert created.status_code == 201, created.text
        task_id = created.json()["id"]

    async with session_factory() as db:
        first_run = await db.scalar(
            select(AutomationRun)
            .where(AutomationRun.rule_id == rule["id"])
            .order_by(AutomationRun.id)
        )
        assert first_run is not None
        assert first_run.status == "pending"

    outcomes = await drain_jobs(session_factory)
    assert outcomes
    assert "failed" not in outcomes

    async with session_factory() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        assert task.priority == "urgent"
        assert task.assignee_id == team.member.id
        assert (
            await db.scalar(
                select(func.count()).select_from(TaskTag).where(TaskTag.task_id == task_id)
            )
            == 1
        )
        assert (
            await db.scalar(
                select(func.count()).select_from(Comment).where(Comment.task_id == task_id)
            )
            == 1
        )
        child = await db.scalar(select(Task).where(Task.parent_task_id == task_id))
        assert child is not None
        assert child.title.startswith("Follow up AUT-")
        webhook_deliveries = await db.scalar(
            select(func.count())
            .select_from(WebhookDelivery)
            .where(WebhookDelivery.subscription_id == subscription_id)
        )
        assert webhook_deliveries is not None and webhook_deliveries >= 1
        run = await db.scalar(
            select(AutomationRun)
            .where(AutomationRun.rule_id == rule["id"])
            .order_by(AutomationRun.id)
        )
        assert run is not None
        assert run.status == "succeeded"
        assert {item["status"] for item in run.actions} == {"succeeded"}
        # Automation actions notify durably (assignment + comment), and the
        # subtask they create fires the same rule once at depth 1.
        notifications = (await db.scalars(select(Notification).order_by(Notification.id))).all()
        assert [(n.type, n.user_id, n.payload.get("task_key"), n.body) for n in notifications] == [
            ("assignment", team.member.id, "AUT-1", "Trigger me"),
            ("comment", team.member.id, "AUT-1", "Automated hello"),
            ("assignment", team.member.id, "AUT-2", "Follow up AUT-1"),
            ("comment", team.member.id, "AUT-2", "Automated hello"),
        ]


async def test_loop_prevention_stops_at_depth_limit(
    team: Team,
    app,
    authed_client,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app.state.session_factory = session_factory
    async with authed_client(team.admin) as client:
        rule = await create_rule(
            client,
            team.project,
            name="Chain",
            actions=[{"type": "create_task", "title": "Next"}],
        )
        created = await client.post(
            f"/api/v1/projects/{team.project.id}/tasks", json={"title": "Root"}
        )
        assert created.status_code == 201
    await drain_jobs(session_factory, limit=30)
    async with session_factory() as db:
        runs = await db.scalar(
            select(func.count())
            .select_from(AutomationRun)
            .where(AutomationRun.rule_id == rule["id"])
        )
        # Depths 0, 1 and 2 run; the depth-3 event is dropped by the collector.
        assert runs == 3
        tasks = await db.scalar(select(func.count()).select_from(Task))
        assert tasks == 4  # root + one task per executed run


async def test_workspace_scoped_rule_applies_to_project_task(
    team: Team,
    app,
    authed_client,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app.state.session_factory = session_factory
    async with authed_client(team.admin) as client:
        created_rule = await client.post(
            f"/api/v1/workspaces/{team.workspace.id}/automation-rules",
            json=rule_payload(
                name="Workspace rule",
                actions=[{"type": "set_priority", "priority": "low"}],
            ),
        )
        assert created_rule.status_code == 201, created_rule.text
        rule = created_rule.json()
        assert rule["project_id"] is None
        task = await client.post(
            f"/api/v1/projects/{team.project.id}/tasks", json={"title": "Workspace hit"}
        )
        task_id = task.json()["id"]
    await drain_jobs(session_factory)
    async with session_factory() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        assert task.priority == "low"
        assert (
            await db.scalar(
                select(func.count())
                .select_from(AutomationRun)
                .where(AutomationRun.rule_id == rule["id"])
            )
            == 1
        )


async def test_scheduler_due_and_scheduled_scans(
    team: Team,
    authed_client,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    overdue = Task(
        project_id=team.project.id,
        workspace_id=team.workspace.id,
        status_id=team.todo.id,
        task_number=1,
        title="Overdue",
        creator_id=team.admin.id,
        position_key="a0",
        due_date=utcnow().date() - timedelta(days=2),
    )
    db_session.add(overdue)
    await db_session.commit()
    async with authed_client(team.admin) as client:
        await create_rule(
            client,
            team.project,
            name="Overdue rule",
            trigger="task.overdue",
            actions=[{"type": "set_priority", "priority": "high"}],
        )
        await create_rule(
            client,
            team.project,
            name="Scheduled rule",
            trigger="scheduled",
            trigger_config={"interval_minutes": 60},
            actions=[{"type": "create_task", "title": "Scheduled task"}],
        )
    async with session_factory() as db:
        first = await scan_automation_triggers(db, now=utcnow())
        second = await scan_automation_triggers(db, now=utcnow())
    assert first >= 2
    assert second == 0
    await drain_jobs(session_factory)
    async with session_factory() as db:
        refreshed = await db.get(Task, overdue.id)
        assert refreshed is not None
        assert refreshed.priority == "high"
        scheduled_runs = await db.scalar(
            select(func.count())
            .select_from(AutomationRun)
            .join(AutomationRule, AutomationRule.id == AutomationRun.rule_id)
            .where(AutomationRule.name == "Scheduled rule")
        )
        assert scheduled_runs == 1


async def test_run_log_listing_and_retry(
    team: Team,
    authed_client,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with authed_client(team.admin) as client:
        rule = await create_rule(
            client,
            team.project,
            actions=[{"type": "set_priority", "priority": "medium"}],
        )
        task = await client.post(
            f"/api/v1/projects/{team.project.id}/tasks", json={"title": "Log me"}
        )
        task_id = task.json()["id"]
        queued = await client.post(f"/api/v1/automation-rules/{rule['id']}/run?task_id={task_id}")
        assert queued.status_code == 201, queued.text
        run_id = queued.json()["id"]
        await drain_jobs(session_factory)
        listed = await client.get(f"/api/v1/automation-rules/{rule['id']}/runs")
        assert listed.status_code == 200
        assert listed.json()["items"][0]["id"] == run_id
        detail = await client.get(f"/api/v1/automation-rules/{rule['id']}/runs/{run_id}")
        assert detail.json()["status"] == "succeeded"
        retried = await client.post(f"/api/v1/automation-rules/{rule['id']}/runs/{run_id}/retry")
        assert retried.status_code == 201, retried.text
        assert retried.json()["attempt"] == 1
        assert retried.json()["status"] == "pending"


async def test_rule_name_uniqueness_is_per_scope_and_db_enforced(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    other_project, _board, _todo, _doing, _done = await create_seeded_project(
        db_session, team.workspace, name="Second", key_prefix="SEC"
    )

    def rule(name: str, project_id: int | None) -> AutomationRule:
        return AutomationRule(
            workspace_id=team.workspace.id,
            project_id=project_id,
            name=name,
            trigger="task.created",
            trigger_config={},
            conditions={"match": "all", "items": []},
            actions=[{"type": "set_priority", "priority": "low"}],
            is_enabled=True,
            created_by_id=team.admin.id,
            updated_by_id=team.admin.id,
            version=1,
            position=1,
        )

    async with session_factory() as db:
        db.add(rule("Shared name", team.project.id))
        await db.commit()
        db.add(rule("Shared name", team.project.id))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()
        # Another project in the same workspace is a different scope.
        db.add(rule("Shared name", other_project.id))
        # A workspace-wide rule with the same name is yet another scope.
        db.add(rule("Shared name", None))
        await db.commit()


async def test_scheduled_scan_pages_without_starvation(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from app.services.automation_engine import _scan_scheduled

    for index in range(5):
        db_session.add(
            AutomationRule(
                workspace_id=team.workspace.id,
                project_id=team.project.id,
                name=f"Scheduled {index}",
                trigger="scheduled",
                trigger_config={"interval_minutes": 60},
                conditions={"match": "all", "items": []},
                actions=[{"type": "create_task", "title": "Tick"}],
                is_enabled=True,
                created_by_id=team.admin.id,
                updated_by_id=team.admin.id,
                version=1,
                position=index,
            )
        )
    await db_session.commit()
    async with session_factory() as db:
        first = await _scan_scheduled(db, now=utcnow(), page_size=2)
        await db.commit()
    async with session_factory() as db:
        second = await _scan_scheduled(db, now=utcnow(), page_size=2)
        await db.commit()
    assert first == 5
    assert second == 0


async def test_automation_run_retention(
    team: Team, authed_client, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with authed_client(team.admin) as client:
        rule = await create_rule(client, team.project)
    async with session_factory() as db:
        old = AutomationRun(
            rule_id=rule["id"],
            rule_version=1,
            trigger="task.created",
            source="activity",
            status="succeeded",
            created_at=utcnow() - timedelta(days=60),
            updated_at=utcnow() - timedelta(days=60),
        )
        pending = AutomationRun(
            rule_id=rule["id"],
            rule_version=1,
            trigger="task.created",
            source="activity",
            status="pending",
        )
        db.add_all([old, pending])
        await db.commit()
        old_id, pending_id = old.id, pending.id
        deleted = await purge_automation_runs(
            db,
            now=utcnow(),
            retention_days=30,
            max_per_rule=0,
            batch_size=100,
            max_per_run=100,
        )
    assert deleted == 1
    async with session_factory() as db:
        assert await db.get(AutomationRun, old_id) is None
        assert await db.get(AutomationRun, pending_id) is not None


# --- EAB-91 review fixes ------------------------------------------------------


async def _seed_task(
    db: AsyncSession,
    project: Project,
    *,
    creator: User,
    title: str = "Task",
    priority: str = "none",
    due_date=None,
) -> Task:
    status = await db.scalar(
        select(TaskStatus)
        .where(TaskStatus.project_id == project.id)
        .order_by(TaskStatus.is_default.desc(), TaskStatus.id)
    )
    assert status is not None
    number = (
        await db.scalar(select(func.max(Task.task_number)).where(Task.project_id == project.id))
        or 0
    ) + 1
    task = Task(
        project_id=project.id,
        workspace_id=project.workspace_id,
        status_id=status.id,
        task_number=number,
        title=title,
        creator_id=creator.id,
        position_key="a0",
        priority=priority,
        due_date=due_date,
    )
    db.add(task)
    # Keep the per-project number sequence ahead of direct seeds: recurrence
    # materialisation allocates from it inside the same project.
    sequence = await db.get(ProjectTaskSequence, project.id)
    if sequence is None:
        db.add(ProjectTaskSequence(project_id=project.id, next_number=number + 1))
    else:
        sequence.next_number = max(sequence.next_number, number + 1)
    await db.commit()
    return task


async def _seed_rule(
    db: AsyncSession,
    team: Team,
    *,
    actions: list[dict[str, object]],
    created_by_id: int | None = None,
    run_as_user_id: int | None = None,
    trigger: str = "task.created",
    conditions: dict[str, object] | None = None,
) -> AutomationRule:
    rule = AutomationRule(
        workspace_id=team.workspace.id,
        project_id=team.project.id,
        # The partial unique (project_id, lower(name)) index is real: seeds in
        # one project must not share a name.
        name=f"Rule {uuid.uuid4().hex[:8]}",
        trigger=trigger,
        trigger_config={},
        conditions=conditions or {"match": "all", "items": []},
        actions=actions,
        is_enabled=True,
        created_by_id=created_by_id if created_by_id is not None else team.admin.id,
        run_as_user_id=run_as_user_id,
        updated_by_id=team.admin.id,
        version=1,
        position=1,
    )
    db.add(rule)
    await db.commit()
    return rule


async def _seed_webhook(db: AsyncSession, project: Project, user: User) -> int:
    subscription = WebhookSubscription(
        project_id=project.id,
        url="https://example.com/hook",
        secret_ciphertext="ciphertext",
        event_types=["automation.rule_fired"],
        is_active=True,
        created_by_id=user.id,
    )
    db.add(subscription)
    await db.commit()
    return subscription.id


async def _queue_run(db: AsyncSession, rule_id: int, task_id: int | None) -> tuple[int, int]:
    run = AutomationRun(
        rule_id=rule_id,
        rule_version=1,
        trigger="task.created",
        source="activity",
        task_id=task_id,
        depth=0,
        status="pending",
        attempt=0,
    )
    db.add(run)
    await db.flush()
    job = SchedulerJob(
        kind="automation.run",
        status="running",
        run_at=utcnow(),
        payload={"run_id": run.id},
        idempotency_key=f"automation.run:{run.id}:0",
        attempts=0,
        max_attempts=3,
    )
    db.add(job)
    await db.commit()
    return run.id, job.id


async def _execute(session_factory: async_sessionmaker[AsyncSession], job_id: int) -> None:
    async with session_factory() as db:
        job = await db.get(SchedulerJob, job_id)
        assert job is not None
        await handle_automation_run(db, job)


async def _run_view(
    session_factory: async_sessionmaker[AsyncSession], run_id: int
) -> dict[str, object]:
    async with session_factory() as db:
        run = await db.get(AutomationRun, run_id)
        assert run is not None
        return {
            "status": run.status,
            "error": run.error,
            "actor_id": run.actor_id,
            "actions": list(run.actions or []),
        }


@pytest.mark.parametrize("kind", ["task", "comment", "notify", "webhook"])
async def test_no_eligible_actor_executes_nothing(
    kind: str,
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    second_outsider = await create_user(db_session, "automation-outsider-2")
    task = await _seed_task(db_session, team.project, creator=team.admin)
    webhook_id = await _seed_webhook(db_session, team.project, team.admin)
    actions_by_kind: dict[str, dict[str, object]] = {
        "task": {"type": "set_priority", "priority": "urgent"},
        "comment": {"type": "add_comment", "comment_body": "should not happen"},
        "notify": {"type": "notify", "user_ids": [team.member.id]},
        "webhook": {"type": "call_webhook", "webhook_id": webhook_id},
    }
    action = actions_by_kind[kind]
    rule = await _seed_rule(
        db_session,
        team,
        actions=[action],
        created_by_id=team.outsider.id,
        run_as_user_id=second_outsider.id,
    )
    run_id, job_id = await _queue_run(db_session, rule.id, task.id)
    await _execute(session_factory, job_id)
    view = await _run_view(session_factory, run_id)
    assert view["status"] == "skipped"
    assert "no eligible actor" in str(view["error"])
    assert view["actor_id"] is None
    assert view["actions"] == []
    async with session_factory() as db:
        refreshed = await db.get(Task, task.id)
        assert refreshed is not None
        assert refreshed.priority == "none"
        assert await db.scalar(select(func.count()).select_from(Comment)) == 0
        assert await db.scalar(select(func.count()).select_from(Notification)) == 0
        assert await db.scalar(select(func.count()).select_from(WebhookDelivery)) == 0


async def test_demoted_creator_without_run_as_is_not_a_system_actor(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    manager = await create_user(db_session, "automation-manager")
    membership = await add_project_member(db_session, team.project, manager, "admin")
    task = await _seed_task(db_session, team.project, creator=team.admin)
    rule = await _seed_rule(
        db_session,
        team,
        actions=[{"type": "set_priority", "priority": "urgent"}],
        created_by_id=manager.id,
    )
    membership.role = "viewer"
    await db_session.commit()
    run_id, job_id = await _queue_run(db_session, rule.id, task.id)
    await _execute(session_factory, job_id)
    view = await _run_view(session_factory, run_id)
    assert view["status"] == "skipped"
    assert "no eligible actor" in str(view["error"])
    async with session_factory() as db:
        refreshed = await db.get(Task, task.id)
        assert refreshed is not None
        assert refreshed.priority == "none"


async def test_run_as_user_is_persisted_as_the_effective_actor(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    task = await _seed_task(db_session, team.project, creator=team.admin)
    rule = await _seed_rule(
        db_session,
        team,
        actions=[{"type": "set_priority", "priority": "high"}],
        created_by_id=team.admin.id,
        run_as_user_id=team.member.id,
    )
    run_id, job_id = await _queue_run(db_session, rule.id, task.id)
    await _execute(session_factory, job_id)
    view = await _run_view(session_factory, run_id)
    assert view["status"] == "succeeded"
    assert view["actor_id"] == team.member.id


async def test_removed_run_as_falls_back_to_creator_and_records_it(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    task = await _seed_task(db_session, team.project, creator=team.admin)
    rule = await _seed_rule(
        db_session,
        team,
        actions=[{"type": "set_priority", "priority": "high"}],
        created_by_id=team.admin.id,
        run_as_user_id=team.outsider.id,
    )
    run_id, job_id = await _queue_run(db_session, rule.id, task.id)
    await _execute(session_factory, job_id)
    view = await _run_view(session_factory, run_id)
    assert view["status"] == "succeeded"
    assert view["actor_id"] == team.admin.id


async def test_manual_run_and_dry_run_reject_out_of_scope_task(
    team: Team,
    authed_client,
    db_session: AsyncSession,
) -> None:
    other_workspace = await create_workspace(db_session, name="Other workspace")
    other_project, _board, _todo, _doing, _done = await create_seeded_project(
        db_session, other_workspace, name="Other", key_prefix="OTH"
    )
    await add_project_member(db_session, other_project, team.admin, "viewer")
    other_task = await _seed_task(db_session, other_project, creator=team.admin)
    async with authed_client(team.admin) as client:
        created = await client.post(
            f"/api/v1/workspaces/{team.workspace.id}/automation-rules",
            json=rule_payload(
                name="Workspace scoped",
                actions=[{"type": "set_priority", "priority": "low"}],
            ),
        )
        assert created.status_code == 201, created.text
        rule_id = created.json()["id"]
    with pytest.raises(AppError) as run_error:
        await run_rule_now(db_session, team.admin, rule_id, task_id=other_task.id)
    assert run_error.value.status == 422
    with pytest.raises(AppError) as dry_error:
        await dry_run_rule(
            db_session,
            team.admin,
            rule_id,
            AutomationDryRunRequest(task_id=other_task.id),
        )
    assert dry_error.value.status == 422
    # A task the caller cannot see stays a 404, never a scope hint.
    hidden_project, _hb, _ht, _hd, _hdd = await create_seeded_project(
        db_session, other_workspace, name="Hidden", key_prefix="HID"
    )
    invisible = await _seed_task(db_session, hidden_project, creator=team.admin)
    with pytest.raises(AppError) as hidden_error:
        await run_rule_now(db_session, team.admin, rule_id, task_id=invisible.id)
    assert hidden_error.value.status == 404


async def test_rule_patch_serialises_on_the_row_version(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    rule = await _seed_rule(
        db_session,
        team,
        actions=[{"type": "set_priority", "priority": "low"}],
    )

    async def patch(session: AsyncSession, name: str):
        return await update_project_rule(
            session,
            team.admin,
            team.project.id,
            rule.id,
            AutomationRulePatch(name=name, version=1),
        )

    async with session_factory() as first, session_factory() as second:
        results = await asyncio.gather(
            patch(first, "First"), patch(second, "Second"), return_exceptions=True
        )
    succeeded = [item for item in results if not isinstance(item, BaseException)]
    conflicts = [item for item in results if isinstance(item, AppError) and item.status == 409]
    assert len(succeeded) == 1
    assert len(conflicts) == 1


async def test_rule_patch_rejects_explicit_null(team: Team, authed_client) -> None:
    async with authed_client(team.admin) as client:
        rule = await create_rule(client, team.project)
        response = await client.patch(
            f"/api/v1/projects/{team.project.id}/automation-rules/{rule['id']}",
            json={"actions": None, "version": 1},
        )
        assert response.status_code == 422


async def test_set_status_respects_dependency_policy_and_ack(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    team.project.dependency_enforcement = "warn"
    await db_session.commit()
    blocker = await _seed_task(db_session, team.project, creator=team.admin)
    blocked = await _seed_task(db_session, team.project, creator=team.admin)
    db_session.add(TaskRelation(task_id=blocker.id, related_task_id=blocked.id, relation="blocks"))
    await db_session.commit()
    doing = team.doing.id

    no_ack = await _seed_rule(
        db_session, team, actions=[{"type": "set_status", "status_id": doing}]
    )
    _run_id, job_id = await _queue_run(db_session, no_ack.id, blocked.id)
    await _execute(session_factory, job_id)
    async with session_factory() as db:
        unchanged = await db.get(Task, blocked.id)
        assert unchanged is not None
        assert unchanged.status_id == team.todo.id

    with_ack = await _seed_rule(
        db_session,
        team,
        actions=[
            {
                "type": "set_status",
                "status_id": doing,
                "acknowledge_blockers": True,
            }
        ],
    )
    _run_id, job_id = await _queue_run(db_session, with_ack.id, blocked.id)
    await _execute(session_factory, job_id)
    async with session_factory() as db:
        moved = await db.get(Task, blocked.id)
        assert moved is not None
        assert moved.status_id == doing

    team.project.dependency_enforcement = "block"
    await db_session.commit()
    # Phase 2 ran in its own session; refresh the stale identity-map row so
    # assigning todo is a real UPDATE instead of a no-op.
    await db_session.refresh(blocked)
    blocked.status_id = team.todo.id
    await db_session.commit()
    blocked_rule = await _seed_rule(
        db_session,
        team,
        actions=[
            {
                "type": "set_status",
                "status_id": doing,
                "acknowledge_blockers": True,
            }
        ],
    )
    _run_id, job_id = await _queue_run(db_session, blocked_rule.id, blocked.id)
    await _execute(session_factory, job_id)
    async with session_factory() as db:
        still = await db.get(Task, blocked.id)
        assert still is not None
        assert still.status_id == team.todo.id


async def test_set_status_records_unblock_notice(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    blocker = await _seed_task(db_session, team.project, creator=team.admin)
    blocked = await _seed_task(db_session, team.project, creator=team.admin)
    db_session.add(TaskRelation(task_id=blocker.id, related_task_id=blocked.id, relation="blocks"))
    await db_session.commit()
    rule = await _seed_rule(
        db_session, team, actions=[{"type": "set_status", "status_id": team.done.id}]
    )
    _run_id, job_id = await _queue_run(db_session, rule.id, blocker.id)
    await _execute(session_factory, job_id)
    async with session_factory() as db:
        unblocked = await db.scalar(
            select(ActivityEventRow).where(
                ActivityEventRow.verb == "task.unblocked",
                ActivityEventRow.task_id == blocked.id,
            )
        )
        assert unblocked is not None


async def test_set_status_materialises_recurrence(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    recurring = await _seed_task(db_session, team.project, creator=team.admin, title="Recurring")
    db_session.add(
        TaskRecurrence(
            project_id=team.project.id,
            task_id=recurring.id,
            created_by_id=team.admin.id,
            freq="daily",
            interval=1,
            timezone="UTC",
            is_active=True,
            version=1,
        )
    )
    await db_session.commit()
    rule = await _seed_rule(
        db_session, team, actions=[{"type": "set_status", "status_id": team.done.id}]
    )
    _run_id, job_id = await _queue_run(db_session, rule.id, recurring.id)
    await _execute(session_factory, job_id)
    async with session_factory() as db:
        successor = await db.scalar(
            select(Task).where(Task.project_id == team.project.id, Task.id != recurring.id)
        )
        assert successor is not None
        assert successor.title == "Recurring"


async def test_concurrent_runs_on_one_task_serialise(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    task = await _seed_task(db_session, team.project, creator=team.admin)
    first = await _seed_rule(
        db_session, team, actions=[{"type": "set_priority", "priority": "high"}]
    )
    second = await _seed_rule(
        db_session, team, actions=[{"type": "set_priority", "priority": "low"}]
    )
    _run_a, job_a = await _queue_run(db_session, first.id, task.id)
    _run_b, job_b = await _queue_run(db_session, second.id, task.id)
    await asyncio.gather(_execute(session_factory, job_a), _execute(session_factory, job_b))
    async with session_factory() as db:
        refreshed = await db.get(Task, task.id)
        assert refreshed is not None
        # Two serialised actions: 1 -> 2 -> 3. A lost update would leave 2.
        assert refreshed.version == 3


async def test_due_scan_progresses_past_the_page_boundary(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.services.automation_engine.MAX_RUNS_PER_RULE_PER_MINUTE", 10000)
    status = await db_session.scalar(
        select(TaskStatus).where(TaskStatus.project_id == team.project.id)
    )
    assert status is not None
    yesterday = utcnow().date() - timedelta(days=1)
    for number in range(1, 506):
        db_session.add(
            Task(
                project_id=team.project.id,
                workspace_id=team.workspace.id,
                status_id=status.id,
                task_number=number,
                title=f"Due {number}",
                creator_id=team.admin.id,
                position_key="a0",
                due_date=yesterday,
            )
        )
    await db_session.commit()
    await _seed_rule(
        db_session,
        team,
        actions=[{"type": "set_priority", "priority": "medium"}],
        trigger="task.overdue",
    )
    total = 0
    for _ in range(10):
        async with session_factory() as db:
            added = await scan_automation_triggers(db, now=utcnow())
        total += added
        if added == 0:
            break
    assert total == 505
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(AutomationRun)) == 505


async def test_dead_letter_is_reconciled_and_retryable(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    rule = await _seed_rule(db_session, team, actions=[{"type": "set_priority", "priority": "low"}])
    run = AutomationRun(
        rule_id=rule.id,
        rule_version=1,
        trigger="task.created",
        source="activity",
        status="pending",
        attempt=0,
    )
    db_session.add(run)
    await db_session.flush()
    job = SchedulerJob(
        kind="automation.run",
        status="dead_letter",
        run_at=utcnow(),
        payload={"run_id": run.id},
        attempts=3,
        max_attempts=3,
        last_error="database exploded",
    )
    db_session.add(job)
    await db_session.commit()
    async with session_factory() as db:
        stored_job = await db.get(SchedulerJob, job.id)
        assert stored_job is not None
        stored_job.last_error = "database exploded"
        await mark_run_dead_letter(db, stored_job)
        await db.commit()
        stored = await db.get(AutomationRun, run.id)
        assert stored is not None
        assert stored.status == "dead_letter"
        retried = await retry_rule_run(db, team.admin, rule.id, run.id)
        assert retried.status == "pending"
        assert retried.attempt == 1
        with pytest.raises(AppError) as active:
            await retry_rule_run(db, team.admin, rule.id, run.id)
        assert active.value.code == "automation_run_active"


async def test_automation_activity_reaches_the_webhook_outbox(
    team: Team,
    app,
    authed_client,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    app.state.session_factory = session_factory
    subscription_id = await _seed_webhook(db_session, team.project, team.admin)
    await _seed_rule(db_session, team, actions=[{"type": "set_priority", "priority": "high"}])
    async with authed_client(team.admin) as client:
        created = await client.post(
            f"/api/v1/projects/{team.project.id}/tasks", json={"title": "Outbox me"}
        )
        assert created.status_code == 201
    await run_one_job(session_factory, now=utcnow(), event_bus=app.state.event_bus)
    async with session_factory() as db:
        delivery = await db.scalar(
            select(WebhookDelivery).where(
                WebhookDelivery.subscription_id == subscription_id,
                WebhookDelivery.event_type == "automation.rule_fired",
            )
        )
        assert delivery is not None
        # Outbox-fed, not the direct call_webhook action (the rule has none).
        assert delivery.activity_id is not None


async def test_tag_actions_record_only_actual_changes(
    team: Team,
    db_session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    extra = Tag(workspace_id=team.workspace.id, name="automation-extra")
    spare = Tag(workspace_id=team.workspace.id, name="automation-spare")
    db_session.add_all([extra, spare])
    await db_session.commit()
    task = await _seed_task(db_session, team.project, creator=team.admin)
    db_session.add(TaskTag(task_id=task.id, tag_id=team.tag.id))
    await db_session.commit()
    await db_session.refresh(task)
    version_before_add = task.version

    add_rule = await _seed_rule(
        db_session,
        team,
        actions=[{"type": "add_tags", "tag_ids": [team.tag.id, extra.id]}],
    )
    add_run_id, add_job_id = await _queue_run(db_session, add_rule.id, task.id)
    await _execute(session_factory, add_job_id)
    add_view = await _run_view(session_factory, add_run_id)
    assert add_view["status"] == "succeeded"
    add_actions = add_view["actions"]
    assert isinstance(add_actions, list)
    assert add_actions[0]["detail"] == "added 1 tag(s)"
    async with session_factory() as db:
        tag_ids = set(
            (await db.scalars(select(TaskTag.tag_id).where(TaskTag.task_id == task.id))).all()
        )
        assert tag_ids == {team.tag.id, extra.id}
        refreshed = await db.get(Task, task.id)
        assert refreshed is not None
        assert refreshed.version == version_before_add + 1
        added_activities = list(
            (
                await db.scalars(
                    select(ActivityEventRow).where(
                        ActivityEventRow.task_id == task.id,
                        ActivityEventRow.verb == "task.tag_added",
                    )
                )
            ).all()
        )
        assert [(row.changes or {}).get("tag_id") for row in added_activities] == [extra.id]
        version_before_remove = refreshed.version

    remove_rule = await _seed_rule(
        db_session,
        team,
        actions=[{"type": "remove_tags", "tag_ids": [team.tag.id, spare.id]}],
    )
    remove_run_id, remove_job_id = await _queue_run(db_session, remove_rule.id, task.id)
    await _execute(session_factory, remove_job_id)
    remove_view = await _run_view(session_factory, remove_run_id)
    assert remove_view["status"] == "succeeded"
    remove_actions = remove_view["actions"]
    assert isinstance(remove_actions, list)
    assert remove_actions[0]["detail"] == "removed 1 tag(s)"
    async with session_factory() as db:
        tag_ids = set(
            (await db.scalars(select(TaskTag.tag_id).where(TaskTag.task_id == task.id))).all()
        )
        assert tag_ids == {extra.id}
        refreshed = await db.get(Task, task.id)
        assert refreshed is not None
        assert refreshed.version == version_before_remove + 1
        removed_activities = list(
            (
                await db.scalars(
                    select(ActivityEventRow).where(
                        ActivityEventRow.task_id == task.id,
                        ActivityEventRow.verb == "task.tag_removed",
                    )
                )
            ).all()
        )
        assert [(row.changes or {}).get("tag_id") for row in removed_activities] == [team.tag.id]

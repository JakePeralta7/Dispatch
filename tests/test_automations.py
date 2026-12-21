"""Automation rules (EAB-91): API, engine, triggers, loops, permissions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.events import ActivityEvent
from app.models import (
    AutomationRule,
    AutomationRun,
    Board,
    Comment,
    Notification,
    Project,
    Tag,
    Task,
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
from app.services.automation_engine import (
    scan_automation_triggers,
    triggers_for_event,
)
from app.services.automations import TaskSnapshot, evaluate_conditions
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
        assert await db.scalar(select(func.count()).select_from(Notification)) == 0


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

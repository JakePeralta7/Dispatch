from __future__ import annotations

import pytest
from sqlalchemy import DateTime, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401  (register every table)
from app.db import Base
from app.models import (
    ActivityEvent,
    Project,
    Task,
    TaskStatus,
    User,
    Workspace,
    WorkspaceMember,
)
from app.ordering import initial_key

EXPECTED_TABLES = {
    "activity_event",
    "api_token",
    "app_setting_secret",
    "app_settings",
    "attachment",
    "automation_rule",
    "automation_run",
    "board",
    "comment",
    "comment_mention",
    "comment_reaction",
    "custom_field",
    "email_action_token",
    "email_outbox",
    "form",
    "form_field",
    "form_submission",
    "dashboard",
    "dashboard_default",
    "dashboard_widget",
    "goal",
    "goal_project",
    "goal_task",
    "portfolio",
    "portfolio_project",
    "inbox_read",
    "mfa_recovery_code",
    "notification",
    "notification_mute",
    "notification_preference",
    "notification_unsubscribe_token",
    "project",
    "project_custom_field",
    "project_member",
    "project_overview",
    "project_resource",
    "project_status_update",
    "project_task_sequence",
    "project_template",
    "push_subscription",
    "saved_filter",
    "saved_view_default",
    "scheduler_job",
    "security_event",
    "session",
    "setup_state",
    "share_link",
    "tag",
    "task",
    "task_approval",
    "task_approval_approver",
    "task_assignee",
    "task_custom_field_value",
    "task_idempotency",
    "task_recurrence",
    "task_recurrence_occurrence",
    "task_relation",
    "task_reminder",
    "task_status",
    "task_tag",
    "task_template",
    "task_watcher",
    "template_instantiation",
    "time_entry",
    "timesheet",
    "user",
    "user_mfa",
    "webhook_delivery",
    "webhook_subscription",
    "workload_capacity",
    "workload_setting",
    "workspace",
    "workspace_member",
}

_EXPECTED_JSONB_COLUMNS = {
    ("activity_event", "changes"),
    ("api_token", "scopes"),
    ("automation_rule", "trigger_config"),
    ("automation_rule", "conditions"),
    ("automation_rule", "actions"),
    ("automation_run", "actions"),
    ("app_settings", "values"),
    ("comment", "body_json"),
    ("custom_field", "options"),
    ("dashboard", "filters"),
    ("dashboard_widget", "config"),
    ("project_custom_field", "default_value"),
    ("task", "custom_fields"),
    ("task_custom_field_value", "value_json"),
    ("task", "description_json"),
    ("task_idempotency", "response_body"),
    ("saved_filter", "criteria"),
    ("saved_filter", "visible_columns"),
    ("scheduler_job", "payload"),
    ("task_recurrence", "month_days"),
    ("task_recurrence", "weekdays"),
    ("webhook_subscription", "event_types"),
    ("webhook_delivery", "payload"),
    ("project_template", "snapshot"),
    ("task_template", "description_json"),
    ("task_template", "custom_fields"),
    ("task_template", "tag_names"),
    ("task_template", "subtasks"),
    ("template_instantiation", "response_body"),
    ("email_outbox", "context"),
    ("notification", "payload"),
    ("form", "default_tag_ids"),
    ("form_submission", "values"),
    ("project_overview", "brief_json"),
    ("project_overview", "key_facts"),
    ("project_status_update", "body_json"),
    ("security_event", "detail"),
}


def test_metadata_has_every_brief_table() -> None:
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_every_table_has_utc_timestamps() -> None:
    for name, table in Base.metadata.tables.items():
        # The idempotency ledgers and intake history are append-once: their
        # contract fixes the columns to created_at only (no updated_at).
        if name in {"task_idempotency", "template_instantiation", "form_submission"}:
            assert "created_at" in table.c and "updated_at" not in table.c
            assert isinstance(table.c.created_at.type, DateTime)
            assert table.c.created_at.type.timezone is True
            continue
        assert "created_at" in table.c, name
        assert "updated_at" in table.c, name
        assert isinstance(table.c.created_at.type, DateTime), name
        assert isinstance(table.c.updated_at.type, DateTime), name
        assert table.c.created_at.type.timezone is True, name
        assert table.c.updated_at.type.timezone is True, name


def test_soft_delete_only_where_the_brief_marks_it() -> None:
    soft_deleted = {name for name, table in Base.metadata.tables.items() if "deleted_at" in table.c}
    assert soft_deleted == {"workspace", "project", "task", "comment", "attachment"}


def test_json_columns_are_jsonb() -> None:
    json_columns = {
        (table.name, column.name)
        for table in Base.metadata.tables.values()
        for column in table.columns
        if isinstance(column.type, JSONB)
    }
    assert json_columns == _EXPECTED_JSONB_COLUMNS


async def _seed_project(db: AsyncSession) -> tuple[User, Workspace, Project, TaskStatus]:
    user = User(username="alice", display_name="Alice", password_hash="hash")
    workspace = Workspace(name="Workspace", slug="workspace")
    db.add_all([user, workspace])
    await db.flush()
    project = Project(workspace_id=workspace.id, name="Project", slug="project", key_prefix="DSP")
    db.add(project)
    await db.flush()
    status = TaskStatus(
        project_id=project.id,
        name="Todo",
        position_key=initial_key(),
        category="todo",
        is_default=True,
    )
    db.add(status)
    await db.flush()
    return user, workspace, project, status


async def test_model_defaults_and_round_trip(db_session: AsyncSession) -> None:
    user, workspace, project, status = await _seed_project(db_session)
    task = Task(
        project_id=project.id,
        workspace_id=workspace.id,
        status_id=status.id,
        task_number=1,
        title="First task",
        creator_id=user.id,
        position_key=initial_key(),
    )
    db_session.add(task)
    await db_session.commit()

    stored = (await db_session.execute(select(Task).where(Task.id == task.id))).scalar_one()
    assert stored.priority == "none"
    assert stored.version == 1
    assert stored.created_at is not None
    assert stored.updated_at is not None
    assert stored.description_json is None


async def test_jsonb_round_trip(db_session: AsyncSession) -> None:
    user, workspace, project, status = await _seed_project(db_session)
    db_session.add(
        Task(
            project_id=project.id,
            workspace_id=workspace.id,
            status_id=status.id,
            task_number=1,
            title="JSON task",
            creator_id=user.id,
            position_key=initial_key(),
            description_json={"root": {"children": []}},
            custom_fields={"severity": 3, "labels": ["a", "b"]},
        )
    )
    await db_session.commit()
    task = (await db_session.execute(select(Task))).scalar_one()
    assert task.description_json == {"root": {"children": []}}
    assert task.custom_fields == {"severity": 3, "labels": ["a", "b"]}


async def test_activity_ids_are_monotonic(db_session: AsyncSession) -> None:
    _, workspace, project, _ = await _seed_project(db_session)
    db_session.add_all(
        [
            ActivityEvent(workspace_id=workspace.id, project_id=project.id, verb="task.created"),
            ActivityEvent(workspace_id=workspace.id, project_id=project.id, verb="task.moved"),
        ]
    )
    await db_session.commit()
    ids = (
        (await db_session.execute(select(ActivityEvent.id).order_by(ActivityEvent.id)))
        .scalars()
        .all()
    )
    assert len(ids) == 2
    assert ids[0] < ids[1]


@pytest.mark.parametrize("role", ["owner", "admin", "member", "viewer"])
async def test_workspace_member_role_accepted(db_session: AsyncSession, role: str) -> None:
    user = User(username=f"user-{role}", display_name=role, password_hash="hash")
    workspace = Workspace(name=f"WS {role}", slug=f"ws-{role}")
    db_session.add_all([user, workspace])
    await db_session.flush()
    db_session.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=role))
    await db_session.commit()


async def test_workspace_member_invalid_role_rejected(db_session: AsyncSession) -> None:
    user = User(username="bob", display_name="Bob", password_hash="hash")
    workspace = Workspace(name="WS", slug="ws")
    db_session.add_all([user, workspace])
    await db_session.flush()
    db_session.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="superuser"))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.parametrize("prefix", ["D", "ABCDEF", "dsp", "D-1", "D S", "\u00c4B"])
async def test_invalid_key_prefix_rejected(db_session: AsyncSession, prefix: str) -> None:
    workspace = Workspace(name="WS", slug=f"ws-{prefix}".replace(" ", "-"))
    db_session.add(workspace)
    await db_session.flush()
    db_session.add(Project(workspace_id=workspace.id, name="P", slug="p", key_prefix=prefix))
    # Six or more characters fail the VARCHAR(5) width before the CHECK can
    # fire; shorter bad values fail the pattern. Both are database rejections.
    with pytest.raises((DataError, IntegrityError)):
        await db_session.commit()
    await db_session.rollback()


async def test_valid_key_prefix_accepted(db_session: AsyncSession) -> None:
    workspace = Workspace(name="WS", slug="ws")
    db_session.add(workspace)
    await db_session.flush()
    db_session.add(Project(workspace_id=workspace.id, name="P", slug="p", key_prefix="DS9"))
    await db_session.commit()

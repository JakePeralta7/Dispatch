"""Migration 0001 against the real PostgreSQL test database.

The schema shape is asserted from the database itself (not from the ORM
metadata): table/column sets, named indexes, unique constraints, primary keys,
``CHECK`` constraint names, and ``jsonb`` column types. That is what makes the
migration the contract later tasks build on.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

import app.models  # noqa: F401  (register every table)
from alembic import command
from app.db import BASELINE_REVISION, Base, alembic_config, init_db

# Indexes the brief names explicitly; they must survive the migration.
_REQUIRED_INDEXES = {
    "ix_session_user_id",
    "ix_task_status_project_position",
    "ix_task_project_status_position",
    "ix_task_assignee_id",
    "ix_task_workspace_assignee",
    "ix_activity_project_id_id",
    "ix_activity_task_id_id",
    "ix_saved_filter_user_id",
    "ix_saved_filter_project_id",
    "ix_saved_view_default_view_id",
    "ix_task_search_vector",
    "ix_comment_search_vector",
    "ix_app_settings_updated_by_user_id",
    "ix_task_idempotency_expires_at",
    "ix_task_project_priority",
    "ix_task_project_due_date",
    "ix_task_project_creator",
    "ix_task_watcher_user_task",
    "ix_webhook_subscription_project_id",
    "ix_webhook_delivery_subscription_id_id",
    "ix_webhook_delivery_due",
    "ix_webhook_delivery_finished_created_at",
    "uq_webhook_delivery_subscription_activity",
    "ix_task_assignee_user_task",
    "ix_task_project_completed_at",
    "ix_dashboard_workspace_id",
    "ix_dashboard_project_id",
    "ix_dashboard_user_id",
    "ix_dashboard_widget_dashboard_position",
    "ix_dashboard_default_dashboard_id",
    "ix_goal_workspace_id",
    "ix_goal_parent_goal_id",
    "ix_goal_owner_id",
    "ix_goal_project_project_id",
    "ix_goal_task_task_id",
    "ix_portfolio_workspace_id",
    "ix_portfolio_owner_id",
    "ix_portfolio_project_project_id",
    "ix_time_entry_task_id",
    "ix_time_entry_project_work_date",
    "ix_time_entry_user_work_date",
    "ix_time_entry_workspace_user_work_date",
    "uq_time_entry_running_user",
    "ix_timesheet_workspace_week",
    "ix_timesheet_workspace_status",
}

_REQUIRED_UNIQUE_CONSTRAINTS = {
    "uq_user_username",
    "uq_user_email",
    "uq_session_token_hash",
    "uq_workspace_slug",
    "uq_project_workspace_slug",
    "uq_project_workspace_key_prefix",
    "uq_task_project_number",
    "uq_task_relation_triple",
    "uq_tag_workspace_name",
    "uq_attachment_storage_key",
    "uq_api_token_token_hash",
    "uq_task_idempotency_scope_key",
    "uq_timesheet_user_week",
}

_REQUIRED_CHECK_CONSTRAINTS = {
    "ck_workspace_member_role",
    "ck_project_member_role",
    "ck_project_key_prefix",
    "ck_task_status_category",
    "ck_task_priority",
    "ck_task_relation_relation",
    "ck_task_relation_no_self_relation",
    "ck_setup_state_id_singleton",
    "ck_app_settings_id_singleton",
    "ck_app_setting_secret_ciphertext_nonempty",
    "ck_webhook_delivery_status",
    "ck_saved_filter_layout",
    "ck_saved_filter_sharing",
    "ck_dashboard_sharing",
    "ck_dashboard_widget_kind",
    "ck_goal_kind",
    "ck_goal_status",
    "ck_goal_progress_mode",
    "ck_goal_progress_range",
    "ck_goal_parent_not_self",
    "ck_time_entry_duration_range",
    "ck_time_entry_state",
    "ck_time_entry_version_positive",
    "ck_timesheet_status",
    "ck_timesheet_week_start_monday",
    "ck_timesheet_version_positive",
}

# Composite/natural primary keys are part of the naming contract.
_REQUIRED_PRIMARY_KEYS = {
    "workspace_member": ["workspace_id", "user_id"],
    "project_member": ["project_id", "user_id"],
    "project_task_sequence": ["project_id"],
    "task_tag": ["task_id", "tag_id"],
    "task_assignee": ["task_id", "user_id"],
    "task_watcher": ["task_id", "user_id"],
    "task_relation": ["id"],
    "inbox_read": ["user_id", "activity_id"],
    "saved_filter": ["id"],
    "saved_view_default": ["user_id", "project_id"],
    "dashboard": ["id"],
    "dashboard_widget": ["id"],
    "dashboard_default": ["user_id", "workspace_id"],
    "form": ["id"],
    "form_field": ["id"],
    "form_submission": ["id"],
    "goal_project": ["goal_id", "project_id"],
    "goal_task": ["goal_id", "task_id"],
    "portfolio_project": ["portfolio_id", "project_id"],
    "time_entry": ["id"],
    "timesheet": ["id"],
}

_REQUIRED_JSONB_COLUMNS = {
    ("api_token", "scopes"),
    ("task", "description_json"),
    ("task", "custom_fields"),
    ("comment", "body_json"),
    ("custom_field", "options"),
    ("project_custom_field", "default_value"),
    ("task_custom_field_value", "value_json"),
    ("activity_event", "changes"),
    ("saved_filter", "criteria"),
    ("saved_filter", "visible_columns"),
    ("dashboard", "filters"),
    ("dashboard_widget", "config"),
    ("app_settings", "values"),
    ("task_idempotency", "response_body"),
    ("scheduler_job", "payload"),
    ("task_recurrence", "weekdays"),
    ("task_recurrence", "month_days"),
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
    # Automation rules (EAB-91) merged with JSONB columns the inventory
    # predated; the schema equality check above is the real contract.
    ("automation_rule", "trigger_config"),
    ("automation_rule", "conditions"),
    ("automation_rule", "actions"),
    ("automation_run", "actions"),
    ("project_overview", "brief_json"),
    ("project_overview", "key_facts"),
    ("project_status_update", "body_json"),
    ("security_event", "detail"),
}

# Every table present at baseline revision 0001, in count-check order.
_BASELINE_TABLES = (
    "user",
    "session",
    "setup_state",
    "api_token",
    "workspace",
    "workspace_member",
    "project",
    "project_member",
    "board",
    "task_status",
    "project_task_sequence",
    "task",
    "tag",
    "task_tag",
    "task_watcher",
    "task_relation",
    "comment",
    "attachment",
    "activity_event",
    "inbox_read",
)

_BASELINE_COUNTS = {
    "user": 2,
    "session": 1,
    "setup_state": 1,
    "api_token": 1,
    "workspace": 1,
    "workspace_member": 2,
    "project": 1,
    "project_member": 2,
    "board": 1,
    "task_status": 2,
    "project_task_sequence": 1,
    "task": 2,
    "tag": 1,
    "task_tag": 1,
    "task_watcher": 1,
    "task_relation": 1,
    "comment": 1,
    "attachment": 1,
    "activity_event": 2,
    "inbox_read": 1,
}


class Structure:
    """The database shape read back through SQLAlchemy's inspector."""

    def __init__(self, sync_conn: Any) -> None:
        inspector = inspect(sync_conn)
        self.table_names = {
            name for name in inspector.get_table_names() if name != "alembic_version"
        }
        self.columns = {
            name: {column["name"] for column in inspector.get_columns(name)}
            for name in self.table_names
        }
        self.indexes = {
            index["name"] for name in self.table_names for index in inspector.get_indexes(name)
        }
        self.unique_constraints = {
            constraint["name"]
            for name in self.table_names
            for constraint in inspector.get_unique_constraints(name)
        }
        self.primary_keys = {
            name: inspector.get_pk_constraint(name)["constrained_columns"]
            for name in self.table_names
        }


async def _run_alembic(
    engine: AsyncEngine,
    cfg: Config,
    action: Callable[[Config, str], Any],
    revision: str,
) -> None:
    async with engine.connect() as conn:

        def _run(sync_conn: Any) -> None:
            cfg.attributes["connection"] = sync_conn
            try:
                action(cfg, revision)
            finally:
                cfg.attributes.pop("connection", None)

        await conn.run_sync(_run)


async def _structure(engine: AsyncEngine) -> Structure:
    async with engine.connect() as conn:
        return await conn.run_sync(Structure)


async def _json_column_types(engine: AsyncEngine) -> set[tuple[str, str]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND udt_name IN ('json', 'jsonb')"
            )
        )
        return {(str(row[0]), str(row[1])) for row in rows}


async def _check_constraint_names(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT conname FROM pg_constraint "
                "WHERE contype = 'c' AND connamespace = current_schema()::regnamespace"
            )
        )
        return {str(row[0]) for row in rows}


async def _metadata_differences(engine: AsyncEngine) -> list[Any]:
    async with engine.connect() as conn:

        def _diff(sync_conn: Any) -> list[Any]:
            # ``alembic_version`` is Alembic's bookkeeping, not part of the
            # application model, so exclude it from the comparison.
            context = MigrationContext.configure(
                sync_conn,
                opts={
                    "include_name": lambda name, type_, parent_names: (
                        not (type_ == "table" and name == "alembic_version")
                    )
                },
            )
            return compare_metadata(context, Base.metadata)

        return await conn.run_sync(_diff)


@pytest.mark.slow
async def test_upgrade_downgrade_and_upgrade_round_trip(
    empty_database: AsyncEngine, database_url: str
) -> None:
    cfg = alembic_config(database_url)
    engine = empty_database
    try:
        await _run_alembic(engine, cfg, command.upgrade, "head")

        structure = await _structure(engine)
        assert structure.table_names == set(Base.metadata.tables)
        assert structure.columns == {
            name: {column.name for column in table.columns}
            for name, table in Base.metadata.tables.items()
        }
        assert _REQUIRED_INDEXES <= structure.indexes
        assert _REQUIRED_UNIQUE_CONSTRAINTS <= structure.unique_constraints
        assert {
            table: structure.primary_keys[table] for table in _REQUIRED_PRIMARY_KEYS
        } == _REQUIRED_PRIMARY_KEYS
        assert await _json_column_types(engine) == _REQUIRED_JSONB_COLUMNS
        assert _REQUIRED_CHECK_CONSTRAINTS <= await _check_constraint_names(engine)
        # The migration is the same schema the models declare: autogenerate
        # must find nothing to change.
        assert await _metadata_differences(engine) == []

        # Upgrading again at head is a no-op.
        await _run_alembic(engine, cfg, command.upgrade, "head")

        await _run_alembic(engine, cfg, command.downgrade, "base")
        emptied = await _structure(engine)
        assert emptied.table_names == set()
        assert emptied.columns == {}
    finally:
        # Leave the shared database at head for the rest of the suite.
        await _run_alembic(engine, cfg, command.upgrade, "head")


async def test_0008_index_migration_is_rerunnable_and_reversible(
    empty_database: AsyncEngine, database_url: str
) -> None:
    cfg = alembic_config(database_url)
    engine = empty_database
    created = {
        "ix_task_project_priority",
        "ix_task_project_due_date",
        "ix_task_project_creator",
        "ix_task_watcher_user_task",
    }
    # 0007 builds the comment parent index in the same startup transaction.
    comment_parent_index = "ix_comment_parent_comment_id"
    try:
        await _run_alembic(engine, cfg, command.upgrade, "0006")
        assert created.isdisjoint((await _structure(engine)).indexes)
        await _run_alembic(engine, cfg, command.upgrade, "0007")
        assert comment_parent_index in (await _structure(engine)).indexes
        # Simulate a partial build: the revision is unstamped but one index
        # already exists (the upgrade uses if_not_exists for this rerun case).
        async with engine.begin() as conn:
            await conn.execute(
                text("CREATE INDEX ix_task_project_priority ON task (project_id, priority)")
            )
        await _run_alembic(engine, cfg, command.upgrade, "0008")
        assert created <= (await _structure(engine)).indexes

        await _run_alembic(engine, cfg, command.downgrade, "0007")
        structure = await _structure(engine)
        assert created.isdisjoint(structure.indexes)
        assert comment_parent_index in structure.indexes

        await _run_alembic(engine, cfg, command.upgrade, "0008")
        assert created <= (await _structure(engine)).indexes
    finally:
        await _run_alembic(engine, cfg, command.upgrade, "head")


async def _seed_populated_baseline(engine: AsyncEngine) -> None:
    """Insert representative pre-upgrade rows into every baseline table."""
    statements: list[tuple[str, dict[str, str]]] = [
        (
            """
            INSERT INTO "user"
                (id, username, email, display_name, password_hash, is_instance_admin)
            VALUES
                (1, 'alice', 'alice@example.com', 'Alice', 'hash-alice', true),
                (2, 'bob', NULL, 'Bob', 'hash-bob', false)
            """,
            {},
        ),
        (
            """
            INSERT INTO session (id, user_id, token_hash, expires_at)
            VALUES (1, 1, :session_hash, now() + interval '1 day')
            """,
            {"session_hash": "a" * 64},
        ),
        (
            """
            INSERT INTO setup_state (id, token_hash, attempts)
            VALUES (1, :setup_hash, 3)
            """,
            {"setup_hash": "b" * 64},
        ),
        (
            """
            INSERT INTO api_token (id, user_id, name, token_hash, scopes)
            VALUES (1, 1, 'CLI', :api_hash, '["tasks:read","tasks:write"]'::jsonb)
            """,
            {"api_hash": "c" * 64},
        ),
        (
            """
            INSERT INTO workspace (id, name, slug, description)
            VALUES (1, 'Acme', 'acme', 'Preserve me')
            """,
            {},
        ),
        (
            """
            INSERT INTO workspace_member (workspace_id, user_id, role)
            VALUES (1, 1, 'owner'), (1, 2, 'viewer')
            """,
            {},
        ),
        (
            """
            INSERT INTO project
                (id, workspace_id, name, slug, key_prefix, description, is_archived)
            VALUES (1, 1, 'Website', 'website', 'WEB', 'Main project', true)
            """,
            {},
        ),
        (
            """
            INSERT INTO project_member (project_id, user_id, role)
            VALUES (1, 1, 'admin'), (1, 2, 'member')
            """,
            {},
        ),
        (
            """
            INSERT INTO board (id, project_id, name, is_default)
            VALUES (1, 1, 'Default', true)
            """,
            {},
        ),
        (
            """
            INSERT INTO task_status
                (id, project_id, name, color, position_key, category, wip_limit, is_default)
            VALUES
                (1, 1, 'Todo', '#112233', 'a0', 'todo', 3, true),
                (2, 1, 'Done', NULL, 'a1', 'done', NULL, false)
            """,
            {},
        ),
        (
            """
            INSERT INTO project_task_sequence (project_id, next_number)
            VALUES (1, 7)
            """,
            {},
        ),
        (
            """
            INSERT INTO task
                (id, project_id, workspace_id, board_id, status_id, parent_task_id,
                 task_number, title, description_json, description_text, priority,
                 assignee_id, creator_id, due_date, start_date, estimate, position_key,
                 version, custom_fields)
            VALUES
                (1, 1, 1, 1, 1, NULL, 1, 'Preserve task',
                 '{"type":"doc","text":"one"}'::jsonb,
                 'Preserve task body searchable', 'high', 2, 1, DATE '2026-12-31',
                 DATE '2026-12-01', 5, 'a0', 4, '{"sprint": 3}'::jsonb),
                (2, 1, 1, 1, 2, 1, 2, 'Child task', NULL, 'child words', 'low',
                 NULL, 1, NULL, NULL, NULL, 'a1', 2, NULL)
            """,
            {},
        ),
        (
            """
            INSERT INTO tag (id, workspace_id, name, color)
            VALUES (1, 1, 'urgent', '#ff0000')
            """,
            {},
        ),
        (
            """
            INSERT INTO task_tag (task_id, tag_id)
            VALUES (1, 1)
            """,
            {},
        ),
        (
            """
            INSERT INTO task_watcher (task_id, user_id)
            VALUES (1, 2)
            """,
            {},
        ),
        (
            """
            INSERT INTO task_relation (id, task_id, related_task_id, relation)
            VALUES (1, 1, 2, 'blocks')
            """,
            {},
        ),
        (
            """
            INSERT INTO comment (id, task_id, author_id, body_json, body_text)
            VALUES (1, 1, 2, '{"type":"doc"}'::jsonb, 'Comment body searchable')
            """,
            {},
        ),
        (
            """
            INSERT INTO attachment
                (id, task_id, comment_id, uploaded_by, filename, content_type,
                 size_bytes, sha256, storage_key)
            VALUES
                (1, 1, 1, 1, 'spec.pdf', 'application/pdf', 12345, :sha256,
                 'attachments/abc123')
            """,
            {"sha256": "d" * 64},
        ),
        (
            """
            INSERT INTO activity_event
                (id, workspace_id, project_id, task_id, actor_id, verb, changes)
            VALUES
                (1, 1, 1, 1, 1, 'task.created',
                 '{"title":["","Preserve task"]}'::jsonb),
                (2, 1, 1, 2, 2, 'task.updated', '{}'::jsonb)
            """,
            {},
        ),
        (
            """
            INSERT INTO inbox_read (user_id, activity_id)
            VALUES (2, 1)
            """,
            {},
        ),
    ]
    async with engine.begin() as conn:
        for statement, params in statements:
            await conn.execute(text(statement), params)


async def _baseline_counts(engine: AsyncEngine) -> dict[str, int]:
    async with engine.connect() as conn:
        return {
            table: int((await conn.execute(text(f'SELECT count(*) FROM "{table}"'))).scalar_one())
            for table in _BASELINE_TABLES
        }


async def test_upgrade_preserves_populated_baseline_data(
    empty_database: AsyncEngine, database_url: str
) -> None:
    """Seeded 0001 rows, keys and constraints survive the upgrade to head."""
    engine = empty_database
    cfg = alembic_config(database_url)
    await _run_alembic(engine, cfg, command.upgrade, BASELINE_REVISION)
    try:
        await _seed_populated_baseline(engine)
        assert await _baseline_counts(engine) == _BASELINE_COUNTS
    except BaseException:
        # Leave the shared database at head if setup fails partway.
        await _run_alembic(engine, cfg, command.upgrade, "head")
        raise

    await init_db(database_url, engine=engine)

    assert await _baseline_counts(engine) == _BASELINE_COUNTS
    async with engine.connect() as conn:
        assert await conn.scalar(text('SELECT count(*) FROM "saved_filter"')) == 0

        assert (
            await conn.execute(
                text(
                    "SELECT username, email, display_name, password_hash, "
                    'is_instance_admin FROM "user" WHERE id = 1'
                )
            )
        ).one() == ("alice", "alice@example.com", "Alice", "hash-alice", True)

        setup = (
            await conn.execute(
                text("SELECT token_hash, attempts, completed_at FROM setup_state WHERE id = 1")
            )
        ).one()
        assert setup[0] == "b" * 64
        assert setup[1] == 3
        assert setup[2] is None

        assert (
            await conn.execute(
                text(
                    'SELECT name, scopes = \'["tasks:read","tasks:write"]\'::jsonb '
                    "FROM api_token WHERE id = 1"
                )
            )
        ).one() == ("CLI", True)

        assert (
            await conn.execute(text("SELECT name, slug, description FROM workspace WHERE id = 1"))
        ).one() == ("Acme", "acme", "Preserve me")
        assert (
            await conn.execute(
                text(
                    "SELECT name, slug, key_prefix, description, is_archived "
                    "FROM project WHERE id = 1"
                )
            )
        ).one() == ("Website", "website", "WEB", "Main project", True)
        assert (
            await conn.execute(
                text("SELECT role FROM workspace_member WHERE workspace_id = 1 ORDER BY user_id")
            )
        ).scalars().all() == ["owner", "viewer"]
        assert (
            await conn.execute(
                text("SELECT role FROM project_member WHERE project_id = 1 ORDER BY user_id")
            )
        ).scalars().all() == ["admin", "member"]
        assert (
            await conn.execute(text("SELECT name, is_default FROM board WHERE id = 1"))
        ).one() == ("Default", True)
        assert (
            await conn.execute(
                text(
                    "SELECT name, color, position_key, category, wip_limit, is_default "
                    "FROM task_status WHERE id = 1"
                )
            )
        ).one() == ("Todo", "#112233", "a0", "todo", 3, True)
        assert (
            await conn.execute(
                text("SELECT next_number FROM project_task_sequence WHERE project_id = 1")
            )
        ).scalar_one() == 7

        assert (
            await conn.execute(
                text(
                    "SELECT project_id, workspace_id, board_id, status_id, parent_task_id, "
                    "task_number, title, description_text, priority, assignee_id, "
                    "creator_id, position_key, version, "
                    'description_json = \'{"type":"doc","text":"one"}\'::jsonb, '
                    "custom_fields = '{\"sprint\": 3}'::jsonb, "
                    "due_date = DATE '2026-12-31', "
                    "start_date = DATE '2026-12-01', estimate "
                    "FROM task WHERE id = 1"
                )
            )
        ).one() == (
            1,
            1,
            1,
            1,
            None,
            1,
            "Preserve task",
            "Preserve task body searchable",
            "high",
            2,
            1,
            "a0",
            4,
            True,
            True,
            True,
            True,
            5,
        )
        assert (
            await conn.execute(
                text("SELECT task_number, title, parent_task_id, version FROM task WHERE id = 2")
            )
        ).one() == (2, "Child task", 1, 2)
        assert (
            await conn.execute(
                text(
                    "SELECT parent.project_id FROM task child "
                    "JOIN task parent ON parent.id = child.parent_task_id WHERE child.id = 2"
                )
            )
        ).scalar_one() == 1
        assert (await conn.execute(text("SELECT name, color FROM tag WHERE id = 1"))).one() == (
            "urgent",
            "#ff0000",
        )
        assert (await conn.execute(text("SELECT task_id, tag_id FROM task_tag"))).one() == (1, 1)
        assert (await conn.execute(text("SELECT task_id, user_id FROM task_watcher"))).one() == (
            1,
            2,
        )
        assert (
            await conn.execute(
                text("SELECT task_id, related_task_id, relation FROM task_relation WHERE id = 1")
            )
        ).one() == (1, 2, "blocks")
        assert (
            await conn.execute(
                text('SELECT body_text, body_json = \'{"type":"doc"}\'::jsonb FROM comment')
            )
        ).one() == ("Comment body searchable", True)
        assert (
            await conn.execute(
                text(
                    "SELECT filename, content_type, size_bytes, sha256, storage_key "
                    "FROM attachment WHERE id = 1"
                )
            )
        ).one() == ("spec.pdf", "application/pdf", 12345, "d" * 64, "attachments/abc123")
        assert (
            await conn.execute(
                text(
                    "SELECT verb, "
                    'changes = \'{"title":["","Preserve task"]}\'::jsonb '
                    "FROM activity_event WHERE id = 1"
                )
            )
        ).one() == ("task.created", True)
        assert (await conn.execute(text("SELECT user_id, activity_id FROM inbox_read"))).one() == (
            2,
            1,
        )

        # 0003 backfilled search vectors from the preserved text columns.
        assert await conn.scalar(
            text(
                "SELECT search_vector = "
                "setweight(to_tsvector('english', title), 'A') || "
                "setweight(to_tsvector('english', coalesce(description_text, '')), 'B') "
                "FROM task WHERE id = 1"
            )
        )
        assert await conn.scalar(
            text(
                "SELECT search_vector = "
                "setweight(to_tsvector('english', coalesce(body_text, '')), 'A') "
                "FROM comment WHERE id = 1"
            )
        )
        assert await conn.scalar(
            text(
                "SELECT search_vector @@ plainto_tsquery('english', 'searchable') "
                "FROM task WHERE id = 1"
            )
        )

    # Unique and foreign-key constraints still reject bad rows after upgrade.
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    'INSERT INTO "user" (username, display_name, password_hash) '
                    "VALUES ('alice', 'Duplicate', 'hash')"
                )
            )
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO task "
                    "(project_id, workspace_id, status_id, task_number, title, "
                    "creator_id, position_key) "
                    "VALUES (999, 1, 1, 99, 'Orphan', 1, 'a9')"
                )
            )


async def test_saved_view_migration_preserves_existing_filters(
    empty_database: AsyncEngine, database_url: str
) -> None:
    """0015 extends saved_filter in place: criteria survive, defaults documented."""
    engine = empty_database
    cfg = alembic_config(database_url)
    await _run_alembic(engine, cfg, command.upgrade, "0014")
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    'INSERT INTO "user" (id, username, display_name, password_hash) '
                    "VALUES (1, 'owner', 'Owner', 'hash')"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO saved_filter (id, user_id, name, criteria) VALUES "
                    '(1, 1, \'Mine\', \'{"assignee_id": "me", "status_ids": [1, 2], '
                    '"custom_sort": "3:desc"}\'::jsonb)'
                )
            )
    except BaseException:
        await _run_alembic(engine, cfg, command.upgrade, "head")
        raise

    await init_db(database_url, engine=engine)

    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT name, criteria, layout, sharing, version, visible_columns, "
                    "sort, group_by FROM saved_filter WHERE id = 1"
                )
            )
        ).one()
        assert row[0] == "Mine"
        # criteria is preserved verbatim, including the legacy custom_sort...
        assert row[1] == {"assignee_id": "me", "status_ids": [1, 2], "custom_sort": "3:desc"}
        # ...which is also promoted into the view sort column.
        assert row[2:] == ("list", "private", 1, [], "field:3:desc", None)
        assert (await conn.execute(text("SELECT to_regclass('saved_view_default')"))).scalar_one()

    # Downgrade drops only the view additions; the saved filter row is preserved.
    try:
        await _run_alembic(engine, cfg, command.downgrade, "0014")
        async with engine.connect() as conn:
            columns = {
                str(row[0])
                for row in (
                    await conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_name = 'saved_filter'"
                        )
                    )
                ).all()
            }
            assert "layout" not in columns and "sharing" not in columns
            assert (
                await conn.execute(text("SELECT to_regclass('saved_view_default')"))
            ).scalar_one() is None
            assert (
                await conn.execute(text("SELECT criteria FROM saved_filter WHERE id = 1"))
            ).scalar_one() == {"assignee_id": "me", "status_ids": [1, 2], "custom_sort": "3:desc"}
    finally:
        await _run_alembic(engine, cfg, command.upgrade, "head")


async def test_timeline_layout_migration_widens_and_restores_the_check(
    empty_database: AsyncEngine, database_url: str
) -> None:
    """0017 admits the timeline layout and downgrade demotes timeline rows."""
    engine = empty_database
    cfg = alembic_config(database_url)
    await _run_alembic(engine, cfg, command.upgrade, "0016")
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    'INSERT INTO "user" (id, username, display_name, password_hash) '
                    "VALUES (1, 'owner', 'Owner', 'hash')"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO saved_filter (id, user_id, name, criteria) VALUES "
                    "(1, 1, 'Mine', '{}'::jsonb)"
                )
            )
    except BaseException:
        await _run_alembic(engine, cfg, command.upgrade, "head")
        raise

    await init_db(database_url, engine=engine)

    async with engine.begin() as conn:
        # The widened check accepts the new layout...
        await conn.execute(text("UPDATE saved_filter SET layout = 'timeline' WHERE id = 1"))
        await conn.execute(
            text(
                "INSERT INTO saved_filter (id, user_id, name, criteria, layout) VALUES "
                "(2, 1, 'Gantt', '{}'::jsonb, 'timeline')"
            )
        )

    try:
        await _run_alembic(engine, cfg, command.downgrade, "0016")
        async with engine.connect() as conn:
            rows = (
                await conn.execute(text("SELECT id, layout FROM saved_filter ORDER BY id"))
            ).all()
            # Downgrade demotes timeline rows instead of failing the constraint swap.
            assert rows == [(1, "list"), (2, "list")]
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(text("UPDATE saved_filter SET layout = 'timeline' WHERE id = 1"))
    finally:
        await _run_alembic(engine, cfg, command.upgrade, "head")


async def test_custom_field_backfill_maps_legacy_jsonb(
    empty_database: AsyncEngine, database_url: str
) -> None:
    """0007 maps every legacy custom_fields key to a typed field/value."""
    engine = empty_database
    cfg = alembic_config(database_url)
    await _run_alembic(engine, cfg, command.upgrade, BASELINE_REVISION)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    'INSERT INTO "user" (id, username, display_name, password_hash) '
                    "VALUES (1, 'owner', 'Owner', 'hash')"
                )
            )
            await conn.execute(
                text("INSERT INTO workspace (id, name, slug) VALUES (1, 'WS', 'ws')")
            )
            await conn.execute(
                text(
                    "INSERT INTO project "
                    "(id, workspace_id, name, slug, key_prefix) "
                    "VALUES (1, 1, 'P', 'p', 'DSP')"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO task_status "
                    "(id, project_id, name, position_key, category, is_default) "
                    "VALUES (1, 1, 'Todo', 'a0', 'todo', true)"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO task "
                    "(id, project_id, workspace_id, status_id, task_number, title, "
                    "creator_id, position_key, custom_fields) VALUES "
                    "(1, 1, 1, 1, 1, 'One', 1, 'a0', "
                    '\'{"sprint": 3, "labels": ["a", "b"], "due": "2026-01-02", '
                    '"flag": true, "note": "hello", "mixed": {"x": 1}}\'::jsonb), '
                    "(2, 1, 1, 1, 2, 'Two', 1, 'a1', "
                    '\'{"sprint": 4, "labels": ["b"], "due": "2026-02-03", '
                    '"flag": false, "note": 5}\'::jsonb)'
                )
            )
    except BaseException:
        await _run_alembic(engine, cfg, command.upgrade, "head")
        raise

    await init_db(database_url, engine=engine)

    async with engine.connect() as conn:
        types = {
            str(name): str(field_type)
            for name, field_type in (
                await conn.execute(text("SELECT name, field_type FROM custom_field"))
            ).all()
        }
        assert types == {
            "sprint": "number",
            "labels": "multi_select",
            "due": "date",
            "flag": "checkbox",
            "note": "text",
            "mixed": "text",
        }
        options = (
            await conn.execute(text("SELECT options FROM custom_field WHERE name = 'labels'"))
        ).scalar_one()
        assert options == [
            {"id": "a", "label": "a", "color": None},
            {"id": "b", "label": "b", "color": None},
        ]
        assert (
            await conn.execute(
                text("SELECT count(*) FROM project_custom_field WHERE project_id = 1")
            )
        ).scalar_one() == 6
        assert (
            await conn.execute(text("SELECT count(*) FROM task_custom_field_value"))
        ).scalar_one() == 11

        rows = (
            await conn.execute(
                text(
                    "SELECT f.name, v.value_json, v.value_text, v.value_number, "
                    "v.value_date, v.value_bool, v.option_ids "
                    "FROM task_custom_field_value v "
                    "JOIN custom_field f ON f.id = v.field_id "
                    "WHERE v.task_id = 1 ORDER BY f.name"
                )
            )
        ).all()
        by_name = {row[0]: row[1:] for row in rows}
        assert by_name["sprint"][0] == 3 and by_name["sprint"][2] == 3
        assert by_name["labels"][0] == ["a", "b"] and by_name["labels"][5] == ["a", "b"]
        assert str(by_name["due"][3]) == "2026-01-02"
        assert by_name["flag"][4] is True
        assert by_name["note"][1] == "hello"
        assert by_name["mixed"][1] == '{"x":1}'

        # The legacy column is deliberately untouched by the backfill.
        assert (
            await conn.execute(text("SELECT custom_fields FROM task WHERE id = 1"))
        ).scalar_one() == {
            "sprint": 3,
            "labels": ["a", "b"],
            "due": "2026-01-02",
            "flag": True,
            "note": "hello",
            "mixed": {"x": 1},
        }

    # Downgrade keeps the legacy column and drops only the new tables; the
    # shared database is left at head for the rest of the suite.
    try:
        await _run_alembic(engine, cfg, command.downgrade, "0006")
        async with engine.connect() as conn:
            for table in ("custom_field", "project_custom_field", "task_custom_field_value"):
                assert (
                    await conn.execute(text(f"SELECT to_regclass('{table}')"))
                ).scalar_one() is None
            legacy = (
                await conn.execute(text("SELECT custom_fields FROM task WHERE id = 1"))
            ).scalar_one()
            assert legacy["sprint"] == 3 and legacy["labels"] == ["a", "b"]
    finally:
        await _run_alembic(engine, cfg, command.upgrade, "head")


async def test_custom_field_backfill_sanitizes_edge_values(
    empty_database: AsyncEngine, database_url: str
) -> None:
    """0007 never aborts on legacy values the projection cannot represent."""
    import json

    from app.schemas.custom_fields import CustomFieldOption

    engine = empty_database
    cfg = alembic_config(database_url)
    await _run_alembic(engine, cfg, command.upgrade, BASELINE_REVISION)
    payloads = [
        json.dumps(
            {
                "big": 1e20,
                "huge": 10**30,
                "tiny": 0.0000004,
                "labels": ["bug", "", "  ", "Bug"],
                "long": "x" * 3000,
            }
        ),
        json.dumps({"labels": ["", "   "]}),
    ]
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    'INSERT INTO "user" (id, username, display_name, password_hash) '
                    "VALUES (1, 'owner', 'Owner', 'hash')"
                )
            )
            await conn.execute(
                text("INSERT INTO workspace (id, name, slug) VALUES (1, 'WS', 'ws')")
            )
            await conn.execute(
                text(
                    "INSERT INTO project (id, workspace_id, name, slug, key_prefix) "
                    "VALUES (1, 1, 'P', 'p', 'DSP')"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO task_status "
                    "(id, project_id, name, position_key, category, is_default) "
                    "VALUES (1, 1, 'Todo', 'a0', 'todo', true)"
                )
            )
            for task_id, payload in enumerate(payloads, start=1):
                await conn.execute(
                    text(
                        "INSERT INTO task "
                        "(id, project_id, workspace_id, status_id, task_number, title, "
                        "creator_id, position_key, custom_fields) "
                        "VALUES (:id, 1, 1, 1, :id, :title, 1, :position, CAST(:payload AS jsonb))"
                    ),
                    {
                        "id": task_id,
                        "title": f"Task {task_id}",
                        "position": f"a{task_id}",
                        "payload": payload,
                    },
                )
    except BaseException:
        await _run_alembic(engine, cfg, command.upgrade, "head")
        raise

    await init_db(database_url, engine=engine)

    async with engine.connect() as conn:
        rows = (
            await conn.execute(text("SELECT name, field_type, options FROM custom_field"))
        ).all()
        by_name = {row[0]: (row[1], row[2]) for row in rows}
        assert set(by_name) == {"big", "huge", "tiny", "labels", "long"}
        assert by_name["big"][0] == by_name["huge"][0] == by_name["tiny"][0] == "number"
        assert by_name["labels"][0] == "multi_select"
        options = [CustomFieldOption.model_validate(option) for option in by_name["labels"][1]]
        assert [option.label for option in options] == ["bug", "Bug (2)"]
        assert len({option.label.casefold() for option in options}) == len(options)

        labels = (
            await conn.execute(
                text(
                    "SELECT value_json, option_ids FROM task_custom_field_value v "
                    "JOIN custom_field f ON f.id = v.field_id "
                    "WHERE f.name = 'labels' AND v.task_id = 1"
                )
            )
        ).one()
        assert labels[0] == ["bug", "bug-2"] and labels[1] == ["bug", "bug-2"]

        # Out-of-range / over-precise numbers and all-empty labels keep only
        # their legacy JSONB representation.
        assert (
            await conn.execute(
                text(
                    "SELECT count(*) FROM task_custom_field_value v "
                    "JOIN custom_field f ON f.id = v.field_id "
                    "WHERE f.name IN ('big', 'huge', 'tiny', 'labels') AND v.task_id = 2"
                )
            )
        ).scalar_one() == 0
        assert (
            await conn.execute(
                text(
                    "SELECT count(*) FROM task_custom_field_value v "
                    "JOIN custom_field f ON f.id = v.field_id "
                    "WHERE f.name IN ('big', 'huge', 'tiny')"
                )
            )
        ).scalar_one() == 0
        assert (
            await conn.execute(
                text(
                    "SELECT length(value_text) FROM task_custom_field_value v "
                    "JOIN custom_field f ON f.id = v.field_id WHERE f.name = 'long'"
                )
            )
        ).scalar_one() == 2000


async def test_task_assignee_backfill_primary_uniqueness_and_downgrade(
    empty_database: AsyncEngine, database_url: str
) -> None:
    """0014 backfills assignee_id as the primary row and downgrades cleanly."""
    engine = empty_database
    cfg = alembic_config(database_url)
    await _run_alembic(engine, cfg, command.upgrade, BASELINE_REVISION)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    'INSERT INTO "user" (id, username, display_name, password_hash) '
                    "VALUES (1, 'owner', 'Owner', 'hash'), (2, 'other', 'Other', 'hash')"
                )
            )
            await conn.execute(
                text("INSERT INTO workspace (id, name, slug) VALUES (1, 'WS', 'ws')")
            )
            await conn.execute(
                text(
                    "INSERT INTO project (id, workspace_id, name, slug, key_prefix) "
                    "VALUES (1, 1, 'P', 'p', 'DSP')"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO task_status "
                    "(id, project_id, name, position_key, category, is_default) "
                    "VALUES (1, 1, 'Todo', 'a0', 'todo', true)"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO task "
                    "(id, project_id, workspace_id, status_id, task_number, title, "
                    "creator_id, position_key, assignee_id) VALUES "
                    "(1, 1, 1, 1, 1, 'Assigned', 1, 'a0', 2), "
                    "(2, 1, 1, 1, 2, 'Unassigned', 1, 'a1', NULL)"
                )
            )
    except BaseException:
        await _run_alembic(engine, cfg, command.upgrade, "head")
        raise

    await init_db(database_url, engine=engine)

    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT task_id, user_id, is_primary FROM task_assignee ORDER BY task_id")
            )
        ).all()
        assert rows == [(1, 2, True)]
        # The legacy column is untouched, so the primary is still readable there.
        assert (
            await conn.execute(text("SELECT assignee_id FROM task WHERE id = 1"))
        ).scalar_one() == 2

    # At most one primary per task, enforced by the partial unique index.
    with pytest.raises(IntegrityError):
        async with engine.begin() as conn:
            await conn.execute(
                text("INSERT INTO task_assignee (task_id, user_id, is_primary) VALUES (1, 1, true)")
            )

    # Downgrade drops only the join table; the primary assignment survives.
    try:
        await _run_alembic(engine, cfg, command.downgrade, "0013")
        async with engine.connect() as conn:
            assert (
                await conn.execute(text("SELECT to_regclass('task_assignee')"))
            ).scalar_one() is None
            assert (
                await conn.execute(text("SELECT assignee_id FROM task WHERE id = 1"))
            ).scalar_one() == 2
    finally:
        await _run_alembic(engine, cfg, command.upgrade, "head")


async def test_project_overview_migration_downgrade_clears_project_update_notifications(
    empty_database: AsyncEngine, database_url: str
) -> None:
    """M-3: the old notification CHECK cannot hold 'project_update' rows.

    A downgrade after real status-update notifications must remove them
    instead of failing, restore the 6-value CHECK, and upgrade cleanly again.
    """
    cfg = alembic_config(database_url)
    engine = empty_database
    try:
        await _run_alembic(engine, cfg, command.upgrade, "head")
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    'INSERT INTO "user" (id, username, display_name, password_hash) '
                    "VALUES (1, 'alice', 'Alice', 'hash')"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO notification (user_id, type, title) VALUES "
                    "(1, 'project_update', 'Status update'), (1, 'mention', 'Mention')"
                )
            )
        await _run_alembic(engine, cfg, command.downgrade, "0020")
        async with engine.connect() as conn:
            remaining = (
                await conn.execute(text("SELECT type FROM notification ORDER BY type"))
            ).scalars()
            assert list(remaining) == ["mention"]
        async with engine.connect() as conn:
            with pytest.raises(IntegrityError):
                await conn.execute(
                    text(
                        "INSERT INTO notification (user_id, type, title) "
                        "VALUES (1, 'project_update', 'not allowed')"
                    )
                )
            await conn.rollback()
        await _run_alembic(engine, cfg, command.upgrade, "head")
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO notification (user_id, type, title) "
                    "VALUES (1, 'project_update', 'allowed again')"
                )
            )
    finally:
        await _run_alembic(engine, cfg, command.upgrade, "head")

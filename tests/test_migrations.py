"""Migration 0001 against the real PostgreSQL test database.

The schema shape is asserted from the database itself (not from the ORM
metadata): table/column sets, named indexes, unique constraints, primary keys,
``CHECK`` constraint names, and ``jsonb`` column types. That is what makes the
migration the contract later tasks build on.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine

import app.models  # noqa: F401  (register every table)
from alembic import command
from app.db import Base, alembic_config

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
    "ix_task_search_vector",
    "ix_comment_search_vector",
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
}

# Composite/natural primary keys are part of the naming contract.
_REQUIRED_PRIMARY_KEYS = {
    "workspace_member": ["workspace_id", "user_id"],
    "project_member": ["project_id", "user_id"],
    "project_task_sequence": ["project_id"],
    "task_tag": ["task_id", "tag_id"],
    "task_watcher": ["task_id", "user_id"],
    "task_relation": ["id"],
    "inbox_read": ["user_id", "activity_id"],
    "saved_filter": ["id"],
}

_REQUIRED_JSONB_COLUMNS = {
    ("api_token", "scopes"),
    ("task", "description_json"),
    ("task", "custom_fields"),
    ("comment", "body_json"),
    ("activity_event", "changes"),
    ("saved_filter", "criteria"),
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

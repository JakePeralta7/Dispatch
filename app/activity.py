"""Append-only activity writer shared by the API and (later) the CLI.

Callers insert through :func:`record_activity` inside their own transaction,
commit, and only then publish the committed row on the event bus
(``ActivityEvent(activity_id=row.id, ...)``) -- subscribers must never see an
uncommitted change. ``actor_id=None`` is a system action (Task 6's CLI), which also passes
``workspace_id=None`` when no workspace exists yet.
``changes`` never carries editor content: description edits are recorded as
the ``{"description": true}`` marker by the task patch path.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ActivityEvent as ActivityEventRow


def json_value(value: object) -> object:
    """JSON-safe activity change value: dates become ISO strings."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


async def record_activity(
    db: AsyncSession,
    *,
    workspace_id: int | None,
    project_id: int | None,
    task_id: int | None,
    actor_id: int | None,
    verb: str,
    changes: dict[str, object] | None = None,
) -> ActivityEventRow:
    """Insert one activity row in the caller's transaction and return it."""
    row = ActivityEventRow(
        workspace_id=workspace_id,
        project_id=project_id,
        task_id=task_id,
        actor_id=actor_id,
        verb=verb,
        changes=changes,
    )
    db.add(row)
    await db.flush()
    return row

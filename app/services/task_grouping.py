"""Task-list grouping: contiguous group order before the requested sort.

Grouping is an ordering contract, not a different response shape: the list
endpoint keeps returning ``Items[TaskRead]`` and clients partition the
page. Built-in keys order in :mod:`app.services.task_queries`; a custom
field reuses its validated typed projection in
:mod:`app.services.custom_fields`.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.custom_fields import apply_task_group
from app.services.task_queries import apply_task_grouping


async def apply_grouping(db: AsyncSession, project_id: int, stmt: Any, group_by: str | None) -> Any:
    """Prepend the group order for *group_by* (None leaves *stmt* unchanged)."""
    if group_by is not None and group_by.startswith("field:"):
        return await apply_task_group(db, project_id, stmt, group_by)
    return apply_task_grouping(stmt, group_by)

"""Shared additive pagination for collection list endpoints.

List endpoints that historically returned every row accept an optional
``limit``/``offset`` window. Omitting ``limit`` keeps the old full-list
behaviour (offset still applies, which is harmless at its 0 default), so the
parameters are strictly additive; a supplied limit is capped at
:data:`MAX_PAGE_SIZE` exactly like the task list.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

MAX_PAGE_SIZE = 500


def paginate(stmt: Any, *, limit: int | None, offset: int = 0) -> Any:
    """Apply an optional page window to *stmt* (limit None returns the rest).

    Returns the same Select expression (typed Any: SQLAlchemy's variadic
    Select parameters cannot express "any column tuple" in a signature).
    """
    stmt = stmt.offset(offset)
    if limit is not None:
        stmt = stmt.limit(min(limit, MAX_PAGE_SIZE))
    return stmt


async def paged_scalars(
    db: AsyncSession, stmt: Any, *, limit: int | None, offset: int = 0
) -> list[Any]:
    """Execute *stmt* with an optional page window and return scalar rows."""
    return list((await db.scalars(paginate(stmt, limit=limit, offset=offset))).all())

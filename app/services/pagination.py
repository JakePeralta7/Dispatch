"""Shared additive pagination for collection list endpoints.

List endpoints that historically returned every row accept an optional
``limit``/``offset`` window. Omitting ``limit`` keeps the old full-list
behaviour (offset still applies, which is harmless at its 0 default), so the
parameters are strictly additive; a supplied limit is capped at
:data:`MAX_PAGE_SIZE` exactly like the task list.
"""

from __future__ import annotations

from typing import Any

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

"""Search result models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.schemas.statuses import StatusSummary


class SearchResultRead(BaseModel):
    """One deduped search hit: the task plus where it matched."""

    task_id: int
    key: str
    title: str
    status: StatusSummary
    project_id: int
    project_name: str
    project_key: str
    matched_in: Literal["key", "title", "description", "comment"]


class SearchItems(BaseModel):
    """Search page envelope: hits plus the opaque cursor for the next page.

    The extra ``next_cursor`` member is additive over the generic
    ``Items[T]`` shape every other collection uses, so existing clients
    that only read ``items`` keep working.
    """

    items: list[SearchResultRead]
    next_cursor: str | None = None

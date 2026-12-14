"""Search result models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.api.schemas.statuses import StatusSummary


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

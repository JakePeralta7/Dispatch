"""Board models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.api.schemas.common import Name150
from app.models import Board


class BoardCreate(BaseModel):
    name: Name150
    is_default: bool = False


class BoardPatch(BaseModel):
    name: Name150 | None = None
    is_default: bool | None = None


class BoardRead(BaseModel):
    id: int
    project_id: int
    name: str
    is_default: bool
    created_at: datetime
    updated_at: datetime


def board_read(board: Board) -> BoardRead:
    return BoardRead(
        id=board.id,
        project_id=board.project_id,
        name=board.name,
        is_default=board.is_default,
        created_at=board.created_at,
        updated_at=board.updated_at,
    )

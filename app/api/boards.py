"""Boards router: parse the request, call the service, serialize the result.

The board lifecycle invariants (one default, last board, in-use, promoting a
survivor) live in `app.services.boards`; this module only translates HTTP.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.boards import BoardCreate, BoardPatch, BoardRead
from app.schemas.common import Items
from app.services import boards as board_service

router = APIRouter(tags=["boards"])


@router.get("/projects/{project_id}/boards", response_model=Items[BoardRead])
async def list_boards(
    project_id: int,
    db: DbSession,
    current: Caller,
    limit: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0),
) -> Items[BoardRead]:
    """List a project's boards (any member, including viewer).

    Optional ``limit``/`offset``; omitting ``limit`` returns the whole list.
    """
    return await board_service.list_boards(db, current.user, project_id, limit=limit, offset=offset)


@router.post("/projects/{project_id}/boards", response_model=BoardRead, status_code=201)
async def create_board(
    project_id: int, payload: BoardCreate, db: DbSession, current: Caller
) -> BoardRead:
    """Create a board (project admin+); the first board becomes default."""
    return await board_service.create_board(db, current.user, project_id, payload)


@router.patch("/projects/{project_id}/boards/{board_id}", response_model=BoardRead)
async def update_board(
    project_id: int,
    board_id: int,
    payload: BoardPatch,
    db: DbSession,
    current: Caller,
) -> BoardRead:
    """Rename a board or make it the project default (project admin+)."""
    return await board_service.update_board(db, current.user, project_id, board_id, payload)


@router.delete("/projects/{project_id}/boards/{board_id}", status_code=204)
async def delete_board(project_id: int, board_id: int, db: DbSession, current: Caller) -> Response:
    """Delete a board (project admin+); last/default/in-use invariants apply."""
    await board_service.delete_board(db, current.user, project_id, board_id)
    return Response(status_code=204)

"""Boards: thin per-project containers with exactly one auto-default board.

v1 board columns are project statuses, so a board carries only a name and the
default flag. The first board of a project is created default (project
creation seeds one); setting another default clears the previous one.
"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select, update

from app.api.authz import require_project_role
from app.api.deps import Caller, DbSession
from app.api.errors import not_found, validation_error
from app.api.schemas import BoardCreate, BoardPatch, BoardRead, Items, board_read
from app.models import Board

router = APIRouter(tags=["boards"])


async def _project_boards(db: DbSession, project_id: int) -> list[Board]:
    return list(
        (
            await db.scalars(
                select(Board)
                .where(Board.project_id == project_id)
                .order_by(Board.is_default.desc(), Board.created_at, Board.id)
            )
        ).all()
    )


@router.get("/projects/{project_id}/boards", response_model=Items[BoardRead])
async def list_boards(project_id: int, db: DbSession, current: Caller) -> Items[BoardRead]:
    """List a project's boards (any member, including viewer)."""
    project, _ = await require_project_role(db, current.user, project_id, "viewer")
    boards = await _project_boards(db, project.id)
    return Items(items=[board_read(board) for board in boards])


@router.post("/projects/{project_id}/boards", response_model=BoardRead, status_code=201)
async def create_board(
    project_id: int, payload: BoardCreate, db: DbSession, current: Caller
) -> BoardRead:
    """Create a board (project admin+); the first board becomes default."""
    project, _ = await require_project_role(db, current.user, project_id, "admin")
    boards = await _project_boards(db, project.id)
    is_default = payload.is_default or not boards
    if is_default:
        await db.execute(
            update(Board).where(Board.project_id == project.id).values(is_default=False)
        )
    board = Board(project_id=project.id, name=payload.name, is_default=is_default)
    db.add(board)
    await db.commit()
    return board_read(board)


@router.patch("/projects/{project_id}/boards/{board_id}", response_model=BoardRead)
async def update_board(
    project_id: int,
    board_id: int,
    payload: BoardPatch,
    db: DbSession,
    current: Caller,
) -> BoardRead:
    """Rename a board or make it the project default (project admin+)."""
    project, _ = await require_project_role(db, current.user, project_id, "admin")
    board = await db.get(Board, board_id)
    if board is None or board.project_id != project.id:
        raise not_found("Board")
    data = payload.model_dump(exclude_unset=True)
    if "name" in data:
        if data["name"] is None:
            raise validation_error(
                "validation_error", "Request validation failed.", "name", "Input should be a string"
            )
        board.name = data["name"]
    if "is_default" in data and data["is_default"] is not None:
        if data["is_default"]:
            await db.execute(
                update(Board)
                .where(Board.project_id == project.id, Board.id != board.id)
                .values(is_default=False)
            )
        board.is_default = bool(data["is_default"])
    await db.commit()
    return board_read(board)

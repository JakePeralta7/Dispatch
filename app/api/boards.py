"""Boards: thin per-project containers with exactly one default board.

v1 board columns are project statuses, so a board carries only a name and the
default flag. A project always keeps at least one board and exactly one
default: the first board is created default, setting another clears the
previous one, deleting the last board is 409 ``last_board``, and deleting the
default promotes the earliest-created survivor. Un-defaulting the current
default without promoting another is 422 ``default_required``.
"""

from __future__ import annotations

from fastapi import APIRouter, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Caller, DbSession
from app.api.errors import conflict, not_found, validation_error
from app.api.schemas.boards import BoardCreate, BoardPatch, BoardRead, board_read
from app.api.schemas.common import Items
from app.models import Board, Task
from app.services.authz import require_project_role

router = APIRouter(tags=["boards"])


async def _project_boards(
    db: AsyncSession, project_id: int, *, for_update: bool = False
) -> list[Board]:
    stmt = (
        select(Board)
        .where(Board.project_id == project_id)
        .order_by(Board.is_default.desc(), Board.created_at, Board.id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return list((await db.scalars(stmt)).all())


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
    # Lock the collection before clearing defaults / inserting (see the
    # matching status path): concurrent creates must not both commit a
    # default.
    boards = await _project_boards(db, project.id, for_update=True)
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
            await _project_boards(db, project.id, for_update=True)
            await db.execute(
                update(Board)
                .where(Board.project_id == project.id, Board.id != board.id)
                .values(is_default=False)
            )
        elif board.is_default:
            raise validation_error(
                "default_required",
                "A project must keep a default board.",
                "is_default",
                "Make another board the default instead.",
            )
        board.is_default = bool(data["is_default"])
    await db.commit()
    return board_read(board)


@router.delete("/projects/{project_id}/boards/{board_id}", status_code=204)
async def delete_board(project_id: int, board_id: int, db: DbSession, current: Caller) -> Response:
    """Delete a board (project admin+); last/default/in-use invariants apply."""
    project, _ = await require_project_role(db, current.user, project_id, "admin")
    boards = await _project_boards(db, project.id, for_update=True)
    board = next((row for row in boards if row.id == board_id), None)
    if board is None:
        raise not_found("Board")
    if len(boards) <= 1:
        raise conflict("last_board", "A project must keep at least one board.")
    in_use = await db.scalar(select(Task.id).where(Task.board_id == board.id).limit(1))
    if in_use is not None:
        raise conflict(
            "board_in_use",
            "This board still owns tasks, including deleted ones; "
            "move them to another board first.",
        )
    was_default = board.is_default
    await db.delete(board)
    if was_default:
        survivor = min(
            (row for row in boards if row.id != board.id),
            key=lambda row: (row.created_at, row.id),
        )
        survivor.is_default = True
    await db.commit()
    return Response(status_code=204)

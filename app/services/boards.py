"""Board lifecycle service: the single owner of board invariants.

A project always keeps at least one board and exactly one default: the first
board is created default, setting another clears the previous one, deleting
the last board is 409 ``last_board``, and deleting the default promotes the
earliest-created survivor. Un-defaulting the current default without promoting
another is 422 ``default_required``, and a board that still owns tasks
(deleted ones included) is 409 ``board_in_use``.

The decisions themselves are pure helpers over in-memory `Board` rows
(`next_is_default`, `check_unset_default`, `ensure_deletable`,
`survivor_after_delete`) so they are testable without Postgres. This module
owns the SQL, locks, commits and errors that used to live in the router;
`app.api.boards` only translates HTTP.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import conflict, not_found, validation_error
from app.models import Board, Task, User
from app.schemas.boards import BoardCreate, BoardPatch, BoardRead, board_read
from app.schemas.common import Items
from app.services.authz import require_project_role
from app.services.pagination import paginate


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


def next_is_default(boards: Sequence[Board], requested: bool) -> bool:
    """The default flag for a new board: requested, or the first board."""
    return requested or not boards


def check_unset_default(board: Board, requested: bool | None) -> None:
    """Refuse clearing the current default; ``None`` is a no-op."""
    if requested is False and board.is_default:
        raise validation_error(
            "default_required",
            "A project must keep a default board.",
            "is_default",
            "Make another board the default instead.",
        )


def ensure_deletable(boards: Sequence[Board]) -> None:
    """Refuse deleting the project's last board."""
    if len(boards) <= 1:
        raise conflict("last_board", "A project must keep at least one board.")


def survivor_after_delete(boards: Sequence[Board], board: Board) -> Board | None:
    """The earliest-created survivor when the default goes, else ``None``."""
    if not board.is_default:
        return None
    survivors = [row for row in boards if row.id != board.id]
    if not survivors:
        return None
    return min(survivors, key=lambda row: (row.created_at, row.id))


async def list_boards(
    db: AsyncSession,
    actor: User,
    project_id: int,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> Items[BoardRead]:
    """List a project's boards (any member, including viewer)."""
    project, _ = await require_project_role(db, actor, project_id, "viewer")
    stmt = paginate(
        select(Board)
        .where(Board.project_id == project.id)
        .order_by(Board.is_default.desc(), Board.created_at, Board.id),
        limit=limit,
        offset=offset,
    )
    boards = list((await db.scalars(stmt)).all())
    return Items(items=[board_read(board) for board in boards])


async def create_board(
    db: AsyncSession, actor: User, project_id: int, payload: BoardCreate
) -> BoardRead:
    """Create a board (project admin+); the first board becomes default."""
    project, _ = await require_project_role(db, actor, project_id, "admin")
    # Lock the collection before clearing defaults / inserting (see the
    # matching status path): concurrent creates must not both commit a
    # default.
    boards = await _project_boards(db, project.id, for_update=True)
    is_default = next_is_default(boards, payload.is_default)
    if is_default:
        await db.execute(
            update(Board).where(Board.project_id == project.id).values(is_default=False)
        )
    board = Board(project_id=project.id, name=payload.name, is_default=is_default)
    db.add(board)
    await db.commit()
    return board_read(board)


async def update_board(
    db: AsyncSession,
    actor: User,
    project_id: int,
    board_id: int,
    payload: BoardPatch,
) -> BoardRead:
    """Rename a board or make it the project default (project admin+)."""
    project, _ = await require_project_role(db, actor, project_id, "admin")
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
        check_unset_default(board, data["is_default"])
        if data["is_default"]:
            await _project_boards(db, project.id, for_update=True)
            await db.execute(
                update(Board)
                .where(Board.project_id == project.id, Board.id != board.id)
                .values(is_default=False)
            )
        board.is_default = bool(data["is_default"])
    await db.commit()
    return board_read(board)


async def delete_board(db: AsyncSession, actor: User, project_id: int, board_id: int) -> None:
    """Delete a board (project admin+); last/default/in-use invariants apply."""
    project, _ = await require_project_role(db, actor, project_id, "admin")
    boards = await _project_boards(db, project.id, for_update=True)
    board = next((row for row in boards if row.id == board_id), None)
    if board is None:
        raise not_found("Board")
    ensure_deletable(boards)
    in_use = await db.scalar(select(Task.id).where(Task.board_id == board.id).limit(1))
    if in_use is not None:
        raise conflict(
            "board_in_use",
            "This board still owns tasks, including deleted ones; "
            "move them to another board first.",
        )
    survivor = survivor_after_delete(boards, board)
    await db.delete(board)
    if survivor is not None:
        survivor.is_default = True
    await db.commit()

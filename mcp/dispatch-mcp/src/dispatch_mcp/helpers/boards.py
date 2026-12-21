"""Board read tools (projects have no single-board GET route)."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import idempotency, runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    all_rows,
    check_updated_at,
    deleted,
    destructive_gate,
    one,
    paged_offset,
    require_mutable,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    BoardId,
    Confirm,
    DestructiveDryRun,
    Detail,
    ExpectedUpdatedAt,
    IdempotencyKey,
    Limit,
    Page,
    PlanToken,
    ProjectId,
)


@runtime.dispatch_errors
def do_list_boards(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 20
) -> ListResult:
    # GET /projects/{project_id}/boards takes optional limit/offset.
    return paged_offset(client, "GET", f"/projects/{project_id}/boards", page=page, limit=limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_boards(
    project_id: ProjectId,
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List project boards (paginated). Not statuses/tasks; see list_statuses/list_tasks."""
    return do_list_boards(runtime.get_client(), project_id, page, limit)


@runtime.dispatch_errors
def do_create_board(
    client: DispatchClient,
    project_id: int,
    name: str,
    is_default: bool | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        body: dict[str, Any] = {"name": name}
        if is_default is not None:
            body["is_default"] = is_default
        return write(client, "POST", f"/projects/{project_id}/boards", json=body)

    return idempotency.run(
        "create_board",
        idempotency_key,
        {"project_id": project_id, "name": name, "is_default": is_default},
        call,
    )


def _find_board(client: DispatchClient, project_id: int, board_id: int) -> dict[str, Any]:
    boards = all_rows(client, "GET", f"/projects/{project_id}/boards")
    board = next((row for row in boards if row.get("id") == board_id), None)
    if board is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"board {board_id} not found in project {project_id}"
        )
    return board


@runtime.dispatch_errors
def do_update_board(
    client: DispatchClient,
    project_id: int,
    board_id: int,
    name: str | None = None,
    is_default: bool | None = None,
    expected_updated_at: str | None = None,
) -> dict[str, Any]:
    require_mutable("update_board", name=name, is_default=is_default)
    if expected_updated_at is not None:
        check_updated_at(_find_board(client, project_id, board_id), expected_updated_at, "board")
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if is_default is not None:
        body["is_default"] = is_default
    return write(client, "PATCH", f"/projects/{project_id}/boards/{board_id}", json=body)


def _delete_board_plan(client: DispatchClient, project_id: int, board_id: int) -> safety.Plan:
    board = _find_board(client, project_id, board_id)
    target = {
        "project_id": project_id,
        **{
            key: board[key]
            for key in ("id", "name", "is_default", "updated_at")
            if board.get(key) is not None
        },
    }
    # The board-columns payload carries a per-status task_count, so the
    # impact is determinable without walking the task list.
    columns = one(client, "GET", f"/projects/{project_id}/boards/{board_id}/columns")
    raw_columns = columns.get("columns")
    target["task_count"] = sum(
        column.get("task_count", 0)
        for column in (raw_columns if isinstance(raw_columns, list) else [])
        if isinstance(column, dict) and isinstance(column.get("task_count"), int)
    )
    return safety.Plan(
        tool="delete_board",
        action="delete board",
        arguments={"project_id": project_id, "board_id": board_id},
        target=target,
        note=(
            "The API refuses to delete the last board, the default board, or a board "
            "that still owns tasks (including deleted ones)."
        ),
    )


@runtime.dispatch_errors
def do_delete_board(
    client: DispatchClient,
    project_id: int,
    board_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_board",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _delete_board_plan(client, project_id, board_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/projects/{project_id}/boards/{board_id}")


def _register_create_board() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def create_board(
        project_id: ProjectId,
        name: str,
        is_default: bool | None = None,
        idempotency_key: IdempotencyKey = None,
    ) -> dict[str, Any]:
        """Create a board in a project (returns board)."""
        return do_create_board(runtime.get_client(), project_id, name, is_default, idempotency_key)


def _register_update_board() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_board(
        project_id: ProjectId,
        board_id: BoardId,
        name: str | None = None,
        is_default: bool | None = None,
        expected_updated_at: ExpectedUpdatedAt = None,
    ) -> dict[str, Any]:
        """Rename a board or make it default (>=1 field); omitted unchanged."""
        return do_update_board(
            runtime.get_client(), project_id, board_id, name, is_default, expected_updated_at
        )


def _register_delete_board() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_board(
        project_id: ProjectId,
        board_id: BoardId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a board; dry_run previews, confirm=true applies."""
        return do_delete_board(
            runtime.get_client(), project_id, board_id, confirm, dry_run, plan_token
        )


_WRITE_REGISTRARS = (
    _register_create_board,
    _register_update_board,
    _register_delete_board,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "do_create_board",
    "do_delete_board",
    "do_list_boards",
    "do_update_board",
    "list_boards",
    "register_writes",
]

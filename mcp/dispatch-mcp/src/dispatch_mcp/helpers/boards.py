"""Board read tools (projects have no single-board GET route)."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import deleted, paged_all, write
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import BoardId, Confirm, Limit, Page, ProjectId


@runtime.dispatch_errors
def do_list_boards(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # GET /projects/{project_id}/boards is unpaginated server-side.
    return paged_all(client, "GET", f"/projects/{project_id}/boards", page=page, limit=limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_boards(project_id: ProjectId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a project's boards (paginated ListResult; sliced client-side)."""
    return do_list_boards(runtime.get_client(), project_id, page, limit)


@runtime.dispatch_errors
def do_create_board(
    client: DispatchClient,
    project_id: int,
    name: str,
    is_default: bool | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"name": name}
    if is_default is not None:
        body["is_default"] = is_default
    return write(client, "POST", f"/projects/{project_id}/boards", json=body)


@runtime.dispatch_errors
def do_update_board(
    client: DispatchClient,
    project_id: int,
    board_id: int,
    name: str | None = None,
    is_default: bool | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name
    if is_default is not None:
        body["is_default"] = is_default
    return write(client, "PATCH", f"/projects/{project_id}/boards/{board_id}", json=body)


@runtime.dispatch_errors
def do_delete_board(
    client: DispatchClient, project_id: int, board_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "delete_board")
    return deleted(client, "DELETE", f"/projects/{project_id}/boards/{board_id}")


def _register_create_board() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def create_board(
        project_id: ProjectId, name: str, is_default: bool | None = None
    ) -> dict[str, Any]:
        """Create a board in a project (returns board)."""
        return do_create_board(runtime.get_client(), project_id, name, is_default)


def _register_update_board() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def update_board(
        project_id: ProjectId,
        board_id: BoardId,
        name: str | None = None,
        is_default: bool | None = None,
    ) -> dict[str, Any]:
        """Rename a board or make it default; omitted fields unchanged."""
        return do_update_board(runtime.get_client(), project_id, board_id, name, is_default)


def _register_delete_board() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_board(
        project_id: ProjectId, board_id: BoardId, confirm: Confirm = False
    ) -> DeletedResult:
        """Delete a board (requires confirm=true)."""
        return do_delete_board(runtime.get_client(), project_id, board_id, confirm)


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

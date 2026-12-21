"""Derived inbox read tools."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import paged_cursor, write
from dispatch_mcp.results import ListResult
from dispatch_mcp.schema import Detail, InboxType, Limit, Page, ProjectId, TaskId

BeforeId = Annotated[
    int,
    Field(
        description="Inbox cursor: return only entries with an id below this (newest first).",
        ge=1,
    ),
]


@runtime.dispatch_errors
def do_list_inbox(
    client: DispatchClient,
    page: int = 1,
    limit: int = 20,
    before_id: int | None = None,
    unread_only: bool = False,
    project_id: int | None = None,
    task_id: int | None = None,
    type: str | None = None,
) -> ListResult:
    # GET /inbox paginates with a before_id cursor (id descending) plus a
    # limit the server caps at 200; paged_cursor walks it to the page.
    params: dict[str, Any] = {}
    if unread_only:
        params["unread_only"] = True
    if project_id is not None:
        params["project_id"] = project_id
    if task_id is not None:
        params["task_id"] = task_id
    if type is not None:
        params["type"] = type
    return paged_cursor(
        client,
        "GET",
        "/inbox",
        params=params or None,
        page=page,
        limit=limit,
        cursor_param="before_id",
        cursor_start=before_id,
        descending=True,
    )


@runtime.tool(annotations=runtime.READ_ONLY)
def list_inbox(
    page: Page = 1,
    limit: Limit = 20,
    before_id: BeforeId | None = None,
    unread_only: bool = False,
    project_id: ProjectId | None = None,
    task_id: TaskId | None = None,
    type: InboxType = None,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List inbox entries newest first (filter type/project/task). Not tasks; use list_tasks."""
    return do_list_inbox(
        runtime.get_client(), page, limit, before_id, unread_only, project_id, task_id, type
    )


@runtime.dispatch_errors
def do_mark_inbox_read(client: DispatchClient, activity_ids: list[int]) -> dict[str, Any]:
    return write(client, "POST", "/inbox/read", json={"activity_ids": activity_ids})


@runtime.dispatch_errors
def do_mark_all_inbox_read(client: DispatchClient) -> dict[str, Any]:
    return write(client, "POST", "/inbox/read-all")


def _register_mark_inbox_read() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def mark_inbox_read(activity_ids: list[int]) -> dict[str, Any]:
        """Mark given inbox/activity ids read (returns {"marked": count})."""
        return do_mark_inbox_read(runtime.get_client(), activity_ids)


def _register_mark_all_inbox_read() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def mark_all_inbox_read() -> dict[str, Any]:
        """Mark every inbox entry read (returns {"marked": count})."""
        return do_mark_all_inbox_read(runtime.get_client())


_WRITE_REGISTRARS = (
    _register_mark_inbox_read,
    _register_mark_all_inbox_read,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "do_list_inbox",
    "do_mark_all_inbox_read",
    "do_mark_inbox_read",
    "list_inbox",
    "register_writes",
]

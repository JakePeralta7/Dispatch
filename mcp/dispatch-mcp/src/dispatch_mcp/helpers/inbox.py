"""Derived inbox read tools."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import paged_cursor
from dispatch_mcp.results import ListResult
from dispatch_mcp.schema import Limit, Page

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
    limit: int = 50,
    before_id: int | None = None,
    unread_only: bool = False,
) -> ListResult:
    # GET /inbox paginates with a before_id cursor (id descending) plus a
    # limit the server caps at 200; paged_cursor walks it to the page.
    params: dict[str, bool] | None = {"unread_only": True} if unread_only else None
    return paged_cursor(
        client,
        "GET",
        "/inbox",
        params=params,
        page=page,
        limit=limit,
        cursor_param="before_id",
        cursor_start=before_id,
        descending=True,
    )


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_inbox(
    page: Page = 1,
    limit: Limit = 50,
    before_id: BeforeId | None = None,
    unread_only: bool = False,
) -> ListResult:
    """List derived inbox entries, newest first (paginated ListResult)."""
    return do_list_inbox(runtime.get_client(), page, limit, before_id, unread_only)


def register_writes() -> None:
    """Inbox writes land in Task 4; nothing registers here yet."""


__all__ = ["do_list_inbox", "list_inbox", "register_writes"]

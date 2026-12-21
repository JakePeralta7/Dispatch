"""Current-user tools."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.operations import Operations
from dispatch_mcp.results import object_value
from dispatch_mcp.schema import Detail


@runtime.dispatch_errors
def do_get_me(client: DispatchClient) -> dict[str, Any]:
    return object_value(client.execute(Operations.AUTH_ME).data)


@runtime.tool(annotations=runtime.READ_ONLY)
def get_me(*, detail: Detail = "detailed") -> dict[str, Any]:
    """Get the authenticated user. Not workspaces; use list_workspaces."""
    return do_get_me(runtime.get_client())


def register_writes() -> None:
    """This domain has no write tools."""


__all__ = ["do_get_me", "get_me", "register_writes"]

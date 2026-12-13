"""Current-user tools."""

from __future__ import annotations

from typing import Any

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import one


@runtime.dispatch_errors
def do_get_me(client: DispatchClient) -> dict[str, Any]:
    return one(client, "GET", "/auth/me")


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_me() -> dict[str, Any]:
    """Get the authenticated user object (GET /auth/me)."""
    return do_get_me(runtime.get_client())


def register_writes() -> None:
    """This domain has no write tools (writes land in Task 4)."""


__all__ = ["do_get_me", "get_me", "register_writes"]

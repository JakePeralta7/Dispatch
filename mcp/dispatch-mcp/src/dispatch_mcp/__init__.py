"""dispatch-mcp: an MCP server (stdio) for the Dispatch REST API."""

from __future__ import annotations

from dispatch_mcp._version import __version__
from dispatch_mcp.server import main

__all__ = ["__version__", "main"]

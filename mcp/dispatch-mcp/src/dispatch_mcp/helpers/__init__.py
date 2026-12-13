"""Domain modules and the write-tool registration entry point.

Importing this package registers every read tool. Write tools are
registered by register_writes(), which server.main calls only after
settings are loaded and only when the process is not read-only.

Tasks 2-3 land every read domain; Task 4 fills in the writes through
register_writes().
"""

from __future__ import annotations

from dispatch_mcp.helpers import (
    boards,
    comments,
    export,
    inbox,
    projects,
    saved_filters,
    search,
    statuses,
    tasks,
    user,
    workspaces,
)

_MODULES = (
    user,
    workspaces,
    projects,
    boards,
    statuses,
    tasks,
    comments,
    search,
    inbox,
    saved_filters,
    export,
)

_writes_registered = False


def register_writes() -> None:
    """Register write tools for every domain exactly once."""
    global _writes_registered
    if _writes_registered:
        return
    for module in _MODULES:
        module.register_writes()
    _writes_registered = True


def writes_registered() -> bool:
    """Report whether write registration ran in this process."""
    return _writes_registered


__all__ = ["register_writes", "writes_registered"]

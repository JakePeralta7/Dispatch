"""Domain modules and the write-tool registration entry point.

Importing this package registers every read tool. Write tools are
registered by register_writes(), which server.main calls only after
settings are loaded and only when the process is not read-only.

Every domain's register_writes() adds its write tools; the package
guard here makes that registration happen at most once per process.
"""

from __future__ import annotations

from dispatch_mcp.helpers import (
    automations,
    boards,
    comments,
    custom_fields,
    dashboards,
    export,
    forms,
    goals,
    inbox,
    meta,
    notifications,
    overview,
    projects,
    saved_filters,
    search,
    sharing,
    statuses,
    tasks,
    templates,
    time_tracking,
    user,
    webhooks,
    workload,
    workspaces,
)

_MODULES = (
    meta,
    user,
    workspaces,
    projects,
    custom_fields,
    boards,
    statuses,
    tasks,
    templates,
    comments,
    search,
    inbox,
    notifications,
    overview,
    saved_filters,
    export,
    forms,
    dashboards,
    goals,
    time_tracking,
    sharing,
    webhooks,
    automations,
    workload,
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

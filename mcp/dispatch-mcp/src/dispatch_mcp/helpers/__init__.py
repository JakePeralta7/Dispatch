"""Domain modules and the write-tool registration entry point.

Importing this package registers every read tool. Write tools are
registered by register_writes(), which server.main calls only after
settings are loaded and only when the process is not read-only.

No domain helper modules land in the scaffold task; Tasks 2-3 add the read
modules here and Task 4 fills in register_writes().
"""

from __future__ import annotations

_writes_registered = False


def register_writes() -> None:
    """Register write tools for every domain exactly once (stub for now)."""
    global _writes_registered
    if _writes_registered:
        return
    _writes_registered = True


def writes_registered() -> bool:
    """Report whether write registration ran in this process."""
    return _writes_registered


__all__ = ["register_writes", "writes_registered"]

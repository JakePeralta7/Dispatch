"""Task wire models used by the operation registry and typed resources.

Re-exported from the generated module so the rest of the client imports task
models from one stable place. Add no behaviour here.
"""

from ._generated import (
    ItemsTaskRead,
    Priority,
    TaskCreate,
    TaskDetailRead,
    TaskKeyRead,
    TaskMove,
    TaskPatch,
    TaskRead,
)

__all__ = [
    "ItemsTaskRead",
    "Priority",
    "TaskCreate",
    "TaskDetailRead",
    "TaskKeyRead",
    "TaskMove",
    "TaskPatch",
    "TaskRead",
]

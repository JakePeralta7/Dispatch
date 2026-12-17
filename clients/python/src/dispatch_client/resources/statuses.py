"""``statuses`` resource."""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult

__all__ = ["StatusesResource"]


class StatusesResource:
    """Typed wrappers for the ``statuses.*`` operations."""

    operation_ids: tuple[str, ...] = ("statuses.list",)

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def list(self, project_id: int) -> OperationResult:
        """List the statuses of a project (``statuses.list``)."""
        return self._execute("statuses.list", path_params={"project_id": project_id})

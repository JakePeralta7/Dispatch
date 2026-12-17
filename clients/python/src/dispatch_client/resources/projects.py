"""``projects`` resource."""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult

__all__ = ["ProjectsResource"]


class ProjectsResource:
    """Typed wrappers for the ``projects.*`` operations."""

    operation_ids: tuple[str, ...] = ("projects.get",)

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def get(self, project_id: int) -> OperationResult:
        """Get one project (``projects.get``)."""
        return self._execute("projects.get", path_params={"project_id": project_id})

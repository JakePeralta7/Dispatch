"""``saved_filters`` resource."""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult
from ..models import SavedFilterCreate, SavedFilterPatch

__all__ = ["SavedFiltersResource"]


class SavedFiltersResource:
    """Typed wrappers for the ``saved_filters.*`` operations."""

    operation_ids: tuple[str, ...] = (
        "saved_filters.list",
        "saved_filters.get",
        "saved_filters.create",
        "saved_filters.update",
        "saved_filters.delete",
        "saved_filters.set_default",
        "saved_filters.clear_default",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def list(self, *, project_id: int | None = None) -> OperationResult:
        """List readable views, optionally scoped to one project."""
        query = {"project_id": project_id} if project_id is not None else None
        return self._execute("saved_filters.list", query=query)

    def get(self, filter_id: int) -> OperationResult:
        """Get one view (shared ones are readable by project members)."""
        return self._execute("saved_filters.get", path_params={"filter_id": filter_id})

    def create(self, body: SavedFilterCreate) -> OperationResult:
        """Create a view."""
        return self._execute("saved_filters.create", body=body)

    def update(self, filter_id: int, body: SavedFilterPatch) -> OperationResult:
        """Patch a view; a stale ``version`` is a 409."""
        return self._execute(
            "saved_filters.update", path_params={"filter_id": filter_id}, body=body
        )

    def delete(self, filter_id: int) -> OperationResult:
        """Delete a view (204)."""
        return self._execute("saved_filters.delete", path_params={"filter_id": filter_id})

    def set_default(self, filter_id: int) -> OperationResult:
        """Make a project-scoped view the caller's default for that project."""
        return self._execute("saved_filters.set_default", path_params={"filter_id": filter_id})

    def clear_default(self, filter_id: int) -> OperationResult:
        """Clear the caller's default when it points at this view (204)."""
        return self._execute("saved_filters.clear_default", path_params={"filter_id": filter_id})

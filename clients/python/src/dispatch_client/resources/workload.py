"""Workload & capacity planning resource (E20)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..executor import OperationResult
from ..models import WorkloadCapacityPut, WorkloadSettingPatch

__all__ = ["WorkloadResource"]


class WorkloadResource:
    """Typed wrappers for the ``workload.*`` operations."""

    operation_ids: tuple[str, ...] = (
        "workload.workspace",
        "workload.project",
        "workload.get_settings",
        "workload.update_settings",
        "workload.list_capacities",
        "workload.set_capacity",
        "workload.clear_capacity",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def workspace(self, workspace_id: int, **filters: Any) -> OperationResult:
        """Per-assignee workload of a workspace (``workload.workspace``)."""
        return self._execute(
            "workload.workspace",
            path_params={"workspace_id": workspace_id},
            query=filters,
        )

    def project(self, project_id: int, **filters: Any) -> OperationResult:
        """Per-assignee workload of one project (``workload.project``)."""
        return self._execute(
            "workload.project",
            path_params={"project_id": project_id},
            query=filters,
        )

    def get_settings(self, workspace_id: int) -> OperationResult:
        """Read workspace workload settings (``workload.get_settings``)."""
        return self._execute("workload.get_settings", path_params={"workspace_id": workspace_id})

    def update_settings(self, workspace_id: int, body: WorkloadSettingPatch) -> OperationResult:
        """Update workload settings (``workload.update_settings``)."""
        return self._execute(
            "workload.update_settings",
            path_params={"workspace_id": workspace_id},
            body=body,
        )

    def list_capacities(self, workspace_id: int) -> OperationResult:
        """List workspace members' capacities (``workload.list_capacities``)."""
        return self._execute("workload.list_capacities", path_params={"workspace_id": workspace_id})

    def set_capacity(
        self, workspace_id: int, user_id: int, body: WorkloadCapacityPut
    ) -> OperationResult:
        """Set one user's capacity override (``workload.set_capacity``)."""
        return self._execute(
            "workload.set_capacity",
            path_params={"workspace_id": workspace_id, "user_id": user_id},
            body=body,
        )

    def clear_capacity(
        self, workspace_id: int, user_id: int, *, version: int | None = None
    ) -> OperationResult:
        """Clear a capacity override; 204 (``workload.clear_capacity``)."""
        query = {} if version is None else {"version": version}
        return self._execute(
            "workload.clear_capacity",
            path_params={"workspace_id": workspace_id, "user_id": user_id},
            query=query,
        )

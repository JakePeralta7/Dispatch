"""``projects`` resource."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..executor import OperationResult
from ..models import (
    CommentCreate,
    CommentPatch,
    ProjectOverviewPatch,
    ProjectResourceCreate,
    ProjectResourceOrder,
    ProjectResourcePatch,
    StatusUpdateCreate,
    StatusUpdatePatch,
)

__all__ = ["ProjectsResource"]


class ProjectsResource:
    """Typed wrappers for the ``projects.*`` operations."""

    operation_ids: tuple[str, ...] = (
        "projects.get",
        "projects.overview.get",
        "projects.overview.update",
        "projects.status_updates.list",
        "projects.status_updates.get",
        "projects.status_updates.create",
        "projects.status_updates.update",
        "projects.status_updates.delete",
        "projects.status_updates.comments.list",
        "projects.status_updates.comments.create",
        "projects.status_updates.comments.update",
        "projects.status_updates.comments.delete",
        "projects.overview.resources.add",
        "projects.overview.resources.update",
        "projects.overview.resources.delete",
        "projects.overview.resources.reorder",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def get(self, project_id: int) -> OperationResult:
        """Get one project (``projects.get``)."""
        return self._execute("projects.get", path_params={"project_id": project_id})

    def get_overview(self, project_id: int) -> OperationResult:
        """Get a project's overview content and health (``projects.overview.get``)."""
        return self._execute("projects.overview.get", path_params={"project_id": project_id})

    def update_overview(self, project_id: int, body: ProjectOverviewPatch) -> OperationResult:
        """Edit the overview brief/key facts (``projects.overview.update``)."""
        return self._execute(
            "projects.overview.update", path_params={"project_id": project_id}, body=body
        )

    def get_status_update(self, project_id: int, update_id: int) -> OperationResult:
        """Get one status update (projects.status_updates.get)."""
        return self._execute(
            "projects.status_updates.get",
            path_params={"project_id": project_id, "update_id": update_id},
        )

    def list_status_updates(self, project_id: int, **filters: Any) -> OperationResult:
        """List a project's status-update history (``projects.status_updates.list``)."""
        return self._execute(
            "projects.status_updates.list",
            path_params={"project_id": project_id},
            query=filters,
        )

    def create_status_update(self, project_id: int, body: StatusUpdateCreate) -> OperationResult:
        """Post a status update (``projects.status_updates.create``)."""
        return self._execute(
            "projects.status_updates.create",
            path_params={"project_id": project_id},
            body=body,
        )

    def update_status_update(
        self, project_id: int, update_id: int, body: StatusUpdatePatch
    ) -> OperationResult:
        """Edit a status update (``projects.status_updates.update``)."""
        return self._execute(
            "projects.status_updates.update",
            path_params={"project_id": project_id, "update_id": update_id},
            body=body,
        )

    def delete_status_update(self, project_id: int, update_id: int) -> OperationResult:
        """Delete a status update; 204 with no body (``projects.status_updates.delete``)."""
        return self._execute(
            "projects.status_updates.delete",
            path_params={"project_id": project_id, "update_id": update_id},
        )

    def list_status_update_comments(
        self, project_id: int, update_id: int, **filters: Any
    ) -> OperationResult:
        """List an update's discussion (``projects.status_updates.comments.list``)."""
        return self._execute(
            "projects.status_updates.comments.list",
            path_params={"project_id": project_id, "update_id": update_id},
            query=filters,
        )

    def create_status_update_comment(
        self, project_id: int, update_id: int, body: CommentCreate
    ) -> OperationResult:
        """Comment on a status update (``projects.status_updates.comments.create``)."""
        return self._execute(
            "projects.status_updates.comments.create",
            path_params={"project_id": project_id, "update_id": update_id},
            body=body,
        )

    def update_status_update_comment(
        self, project_id: int, update_id: int, comment_id: int, body: CommentPatch
    ) -> OperationResult:
        """Edit one's own comment (projects.status_updates.comments.update)."""
        return self._execute(
            "projects.status_updates.comments.update",
            path_params={
                "project_id": project_id,
                "update_id": update_id,
                "comment_id": comment_id,
            },
            body=body,
        )

    def delete_status_update_comment(
        self, project_id: int, update_id: int, comment_id: int
    ) -> OperationResult:
        """Delete one's own comment (projects.status_updates.comments.delete)."""
        return self._execute(
            "projects.status_updates.comments.delete",
            path_params={
                "project_id": project_id,
                "update_id": update_id,
                "comment_id": comment_id,
            },
        )

    def add_resource(self, project_id: int, body: ProjectResourceCreate) -> OperationResult:
        """Add an overview resource link (projects.overview.resources.add)."""
        return self._execute(
            "projects.overview.resources.add",
            path_params={"project_id": project_id},
            body=body,
        )

    def update_resource(
        self, project_id: int, resource_id: int, body: ProjectResourcePatch
    ) -> OperationResult:
        """Rename/re-target a resource link (projects.overview.resources.update)."""
        return self._execute(
            "projects.overview.resources.update",
            path_params={"project_id": project_id, "resource_id": resource_id},
            body=body,
        )

    def delete_resource(self, project_id: int, resource_id: int) -> OperationResult:
        """Remove a resource link (projects.overview.resources.delete)."""
        return self._execute(
            "projects.overview.resources.delete",
            path_params={"project_id": project_id, "resource_id": resource_id},
        )

    def reorder_resources(self, project_id: int, body: ProjectResourceOrder) -> OperationResult:
        """Rewrite the resource order (projects.overview.resources.reorder)."""
        return self._execute(
            "projects.overview.resources.reorder",
            path_params={"project_id": project_id},
            body=body,
        )

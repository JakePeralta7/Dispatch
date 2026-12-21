"""``share_links`` and ``guests`` resources (E19 external sharing)."""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult
from ..models import GuestCreate, GuestPatch, ShareLinkCreate

__all__ = ["GuestsResource", "ShareLinksResource"]


class ShareLinksResource:
    """Typed wrappers for the ``share_links.*`` operations."""

    operation_ids: tuple[str, ...] = (
        "share_links.list",
        "share_links.create",
        "share_links.get",
        "share_links.revoke",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def list(
        self, project_id: int, *, limit: int | None = None, offset: int = 0
    ) -> OperationResult:
        """List a project's share links, newest first (``share_links.list``)."""
        query: dict[str, int] = {"offset": offset}
        if limit is not None:
            query["limit"] = limit
        return self._execute(
            "share_links.list", path_params={"project_id": project_id}, query=query
        )

    def create(self, project_id: int, body: ShareLinkCreate) -> OperationResult:
        """Create a read-only link; the token is in the response once (``share_links.create``)."""
        return self._execute(
            "share_links.create", path_params={"project_id": project_id}, body=body
        )

    def get(self, project_id: int, share_link_id: int) -> OperationResult:
        """Get one link's metadata (``share_links.get``)."""
        return self._execute(
            "share_links.get",
            path_params={"project_id": project_id, "share_link_id": share_link_id},
        )

    def revoke(self, project_id: int, share_link_id: int) -> OperationResult:
        """Revoke a link; 204 (``share_links.revoke``)."""
        return self._execute(
            "share_links.revoke",
            path_params={"project_id": project_id, "share_link_id": share_link_id},
        )


class GuestsResource:
    """Typed wrappers for the ``guests.*`` operations."""

    operation_ids: tuple[str, ...] = (
        "guests.list",
        "guests.invite",
        "guests.get",
        "guests.update",
        "guests.revoke",
        "guests.projects.grant",
        "guests.projects.revoke",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def list(
        self, workspace_id: int, *, limit: int | None = None, offset: int = 0
    ) -> OperationResult:
        """List workspace guests with grants (``guests.list``)."""
        query: dict[str, int] = {"offset": offset}
        if limit is not None:
            query["limit"] = limit
        return self._execute("guests.list", path_params={"workspace_id": workspace_id}, query=query)

    def invite(self, workspace_id: int, body: GuestCreate) -> OperationResult:
        """Invite a user as a guest with explicit grants (``guests.invite``)."""
        return self._execute("guests.invite", path_params={"workspace_id": workspace_id}, body=body)

    def get(self, workspace_id: int, user_id: int) -> OperationResult:
        """Get one guest (``guests.get``)."""
        return self._execute(
            "guests.get", path_params={"workspace_id": workspace_id, "user_id": user_id}
        )

    def update(self, workspace_id: int, user_id: int, body: GuestPatch) -> OperationResult:
        """Replace a guest's grants (``guests.update``)."""
        return self._execute(
            "guests.update",
            path_params={"workspace_id": workspace_id, "user_id": user_id},
            body=body,
        )

    def revoke(self, workspace_id: int, user_id: int) -> OperationResult:
        """Remove a guest and every grant; 204 (``guests.revoke``)."""
        return self._execute(
            "guests.revoke", path_params={"workspace_id": workspace_id, "user_id": user_id}
        )

    def grant_project(
        self, workspace_id: int, user_id: int, project_id: int, *, access: str = "read"
    ) -> OperationResult:
        """Grant one project as read or comment (``guests.projects.grant``)."""
        return self._execute(
            "guests.projects.grant",
            path_params={
                "workspace_id": workspace_id,
                "user_id": user_id,
                "project_id": project_id,
            },
            query={"access": access},
        )

    def revoke_project(self, workspace_id: int, user_id: int, project_id: int) -> OperationResult:
        """Remove one project grant; 204 (``guests.projects.revoke``)."""
        return self._execute(
            "guests.projects.revoke",
            path_params={
                "workspace_id": workspace_id,
                "user_id": user_id,
                "project_id": project_id,
            },
        )

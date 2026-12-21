"""``notifications`` resource.

Covers the caller's own routing settings, mutes and the inbox badge; the
unsubscribe route is intentionally not wrapped (its bearer token arrives from
an email footer, not an API session).
"""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult

__all__ = ["NotificationsResource"]


class NotificationsResource:
    """Typed wrappers for the ``notifications.*`` and inbox badge operations."""

    operation_ids: tuple[str, ...] = (
        "notifications.get_preferences",
        "notifications.update_preferences",
        "notifications.list_mutes",
        "notifications.create_mute",
        "notifications.delete_mute",
        "inbox.unread_count",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def get_preferences(self) -> OperationResult:
        """Get the caller's notification routing settings."""
        return self._execute("notifications.get_preferences")

    def update_preferences(
        self,
        *,
        expected_version: int,
        in_app_enabled: bool | None = None,
        email_enabled: bool | None = None,
        digest_cadence: str | None = None,
        digest_hour: int | None = None,
        timezone: str | None = None,
    ) -> OperationResult:
        """Update routing settings; a stale version is a 409 conflict."""
        body: dict[str, object] = {"expected_version": expected_version}
        if in_app_enabled is not None:
            body["in_app_enabled"] = in_app_enabled
        if email_enabled is not None:
            body["email_enabled"] = email_enabled
        if digest_cadence is not None:
            body["digest_cadence"] = digest_cadence
        if digest_hour is not None:
            body["digest_hour"] = digest_hour
        if timezone is not None:
            body["timezone"] = timezone
        return self._execute("notifications.update_preferences", body=body)

    def list_mutes(self) -> OperationResult:
        """List the caller's muted projects and tasks."""
        return self._execute("notifications.list_mutes")

    def create_mute(
        self, *, project_id: int | None = None, task_id: int | None = None
    ) -> OperationResult:
        """Mute exactly one project or task."""
        body: dict[str, object] = {}
        if project_id is not None:
            body["project_id"] = project_id
        if task_id is not None:
            body["task_id"] = task_id
        return self._execute("notifications.create_mute", body=body)

    def delete_mute(self, mute_id: int) -> OperationResult:
        """Delete one of the caller's mutes (204 No Content)."""
        return self._execute("notifications.delete_mute", path_params={"mute_id": mute_id})

    def inbox_unread_count(self) -> OperationResult:
        """Unread inbox count for the nav badge."""
        return self._execute("inbox.unread_count")

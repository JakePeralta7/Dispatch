"""Notification preference, mute and inbox-badge tools.

Routing updates are versioned writes (the API's ``expected_version`` is the
concurrency token, so a stale caller gets CONFLICT instead of overwriting a
newer choice), mutes are idempotent creates plus a destructive delete with
the shared dry-run/confirm/plan-token gate, and the unread count is a cheap
read for badges. Everything here is scoped to the caller's own preferences:
the API never accepts another user's id.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from dispatch_mcp import runtime, safety
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import (
    all_rows,
    deleted,
    destructive_gate,
    one,
    paged_all,
    require_mutable,
    write,
)
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import (
    Confirm,
    DestructiveDryRun,
    Detail,
    Limit,
    Page,
    PlanToken,
    ProjectId,
    TaskId,
)

DigestCadence = Literal["off", "immediate", "daily", "weekly"]
InboxFilterType = Literal["mention", "comment", "assignment", "reminder", "task"]

MuteId = Annotated[
    int,
    Field(description="Notification mute id (from list_notification_mutes).", ge=1),
]

ExpectedVersion = Annotated[
    int,
    Field(
        description=(
            "The preference version you last read; a mismatch returns CONFLICT "
            "with the current state and writes nothing."
        ),
        ge=1,
    ),
]


@runtime.dispatch_errors
def do_get_notification_preferences(client: DispatchClient) -> dict[str, Any]:
    return one(client, "GET", "/notification-preferences")


@runtime.tool(annotations=runtime.READ_ONLY)
def get_notification_preferences(*, detail: Detail = "detailed") -> dict[str, Any]:
    """Get notification routing settings. Not inbox; use list_inbox."""
    return do_get_notification_preferences(runtime.get_client())


@runtime.dispatch_errors
def do_list_notification_mutes(
    client: DispatchClient, page: int = 1, limit: int = 20
) -> ListResult:
    # GET /notification-mutes is unpaginated server-side; slice locally.
    return paged_all(client, "GET", "/notification-mutes", page=page, limit=limit)


@runtime.tool(annotations=runtime.READ_ONLY)
def list_notification_mutes(
    page: Page = 1,
    limit: Limit = 20,
    *,
    detail: Detail = "detailed",
) -> ListResult:
    """List your muted projects/tasks. Not preferences; use get_notification_preferences."""
    return do_list_notification_mutes(runtime.get_client(), page, limit)


@runtime.dispatch_errors
def do_get_inbox_unread_count(client: DispatchClient) -> dict[str, Any]:
    return one(client, "GET", "/inbox/unread-count")


@runtime.tool(annotations=runtime.READ_ONLY)
def get_inbox_unread_count(*, detail: Detail = "detailed") -> dict[str, Any]:
    """Get the unread inbox count for the caller ({"unread": n})."""
    return do_get_inbox_unread_count(runtime.get_client())


@runtime.dispatch_errors
def do_update_notification_preferences(
    client: DispatchClient,
    expected_version: int,
    in_app_enabled: bool | None = None,
    email_enabled: bool | None = None,
    digest_cadence: str | None = None,
    digest_hour: int | None = None,
    timezone: str | None = None,
) -> dict[str, Any]:
    require_mutable(
        "update_notification_preferences",
        in_app_enabled=in_app_enabled,
        email_enabled=email_enabled,
        digest_cadence=digest_cadence,
        digest_hour=digest_hour,
        timezone=timezone,
    )
    body: dict[str, Any] = {"expected_version": expected_version}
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
    return write(client, "PUT", "/notification-preferences", json=body)


@runtime.dispatch_errors
def do_create_notification_mute(
    client: DispatchClient, project_id: int | None = None, task_id: int | None = None
) -> dict[str, Any]:
    if (project_id is None) == (task_id is None):
        raise runtime.DispatchMcpError(
            "INVALID_INPUT", "create_notification_mute: pass exactly one of project_id/task_id"
        )
    body: dict[str, Any] = {}
    if project_id is not None:
        body["project_id"] = project_id
    if task_id is not None:
        body["task_id"] = task_id
    return write(client, "POST", "/notification-mutes", json=body)


def _mute_plan(client: DispatchClient, mute_id: int) -> safety.Plan:
    rows = all_rows(client, "GET", "/notification-mutes")
    match = next((row for row in rows if row.get("id") == mute_id), None)
    if match is None:
        raise runtime.DispatchMcpError(
            "NOT_FOUND", f"notification mute {mute_id} not found (it may already be deleted)"
        )
    target = {
        key: match[key]
        for key in (
            "id",
            "project_id",
            "project_name",
            "task_id",
            "task_key",
            "task_title",
            "created_at",
        )
        if match.get(key) is not None
    }
    return safety.Plan(
        tool="delete_notification_mute",
        action="delete notification mute",
        arguments={"mute_id": mute_id},
        target=target,
    )


@runtime.dispatch_errors
def do_delete_notification_mute(
    client: DispatchClient,
    mute_id: int,
    confirm: bool = False,
    dry_run: bool = False,
    plan_token: str | None = None,
) -> DeletedResult:
    gate = destructive_gate(
        "delete_notification_mute",
        confirm=confirm,
        dry_run=dry_run,
        plan_token=plan_token,
        plan=lambda: _mute_plan(client, mute_id),
    )
    if gate is not None:
        return gate
    return deleted(client, "DELETE", f"/notification-mutes/{mute_id}")


def _register_update_notification_preferences() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE)
    def update_notification_preferences(
        expected_version: ExpectedVersion,
        in_app_enabled: bool | None = None,
        email_enabled: bool | None = None,
        digest_cadence: DigestCadence | None = None,
        digest_hour: Annotated[int | None, Field(ge=0, le=23)] = None,
        timezone: str | None = None,
    ) -> dict[str, Any]:
        """Update routing settings (>=1 field); expected_version guards races."""
        return do_update_notification_preferences(
            runtime.get_client(),
            expected_version,
            in_app_enabled,
            email_enabled,
            digest_cadence,
            digest_hour,
            timezone,
        )


def _register_create_notification_mute() -> None:
    @runtime.tool(annotations=runtime.WRITE_SAFE_IDEMPOTENT)
    def create_notification_mute(
        project_id: ProjectId | None = None, task_id: TaskId | None = None
    ) -> dict[str, Any]:
        """Mute one project or task (exactly one id; returns the mute)."""
        return do_create_notification_mute(runtime.get_client(), project_id, task_id)


def _register_delete_notification_mute() -> None:
    @runtime.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_notification_mute(
        mute_id: MuteId,
        confirm: Confirm = False,
        dry_run: DestructiveDryRun = False,
        plan_token: PlanToken = None,
    ) -> DeletedResult:
        """Delete a mute; dry_run previews, confirm=true applies."""
        return do_delete_notification_mute(
            runtime.get_client(), mute_id, confirm, dry_run, plan_token
        )


_WRITE_REGISTRARS = (
    _register_update_notification_preferences,
    _register_create_notification_mute,
    _register_delete_notification_mute,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "DigestCadence",
    "InboxFilterType",
    "MuteId",
    "do_create_notification_mute",
    "do_delete_notification_mute",
    "do_get_inbox_unread_count",
    "do_get_notification_preferences",
    "do_list_notification_mutes",
    "do_update_notification_preferences",
    "get_inbox_unread_count",
    "get_notification_preferences",
    "list_notification_mutes",
    "register_writes",
]

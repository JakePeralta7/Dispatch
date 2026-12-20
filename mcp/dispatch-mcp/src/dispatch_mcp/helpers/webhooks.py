"""Outbound webhook subscription and delivery-log tools (E10)."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.helpers._shared import deleted, one, paged_all, paged_offset, write
from dispatch_mcp.results import DeletedResult, ListResult
from dispatch_mcp.schema import Confirm, Limit, Page, ProjectId

WebhookId = Annotated[
    int,
    Field(description="Webhook subscription id within the project.", ge=1),
]

DeliveryId = Annotated[
    int,
    Field(description="Webhook delivery id within the subscription.", ge=1),
]

EventTypes = Annotated[
    list[str],
    Field(
        description=(
            "Event types to subscribe, for example task.created, task.updated, "
            "comment.created, project.updated or status.updated. Unknown types "
            "are rejected by the API."
        ),
        min_length=1,
    ),
]


@runtime.dispatch_errors
def do_list_webhooks(
    client: DispatchClient, project_id: int, page: int = 1, limit: int = 50
) -> ListResult:
    # GET /projects/{project_id}/webhooks is unpaginated server-side.
    return paged_all(client, "GET", f"/projects/{project_id}/webhooks", page=page, limit=limit)


@runtime.dispatch_errors
def do_get_webhook(client: DispatchClient, project_id: int, webhook_id: int) -> dict[str, object]:
    return one(client, "GET", f"/projects/{project_id}/webhooks/{webhook_id}")


@runtime.dispatch_errors
def do_create_webhook(
    client: DispatchClient,
    project_id: int,
    url: str,
    event_types: list[str],
    is_active: bool = True,
) -> dict[str, Any]:
    return write(
        client,
        "POST",
        f"/projects/{project_id}/webhooks",
        json={"url": url, "event_types": event_types, "is_active": is_active},
    )


@runtime.dispatch_errors
def do_update_webhook(
    client: DispatchClient,
    project_id: int,
    webhook_id: int,
    url: str | None = None,
    event_types: list[str] | None = None,
    is_active: bool | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if url is not None:
        body["url"] = url
    if event_types is not None:
        body["event_types"] = event_types
    if is_active is not None:
        body["is_active"] = is_active
    return write(client, "PATCH", f"/projects/{project_id}/webhooks/{webhook_id}", json=body)


@runtime.dispatch_errors
def do_delete_webhook(
    client: DispatchClient, project_id: int, webhook_id: int, confirm: bool = False
) -> DeletedResult:
    runtime.require_confirm(confirm, "delete_webhook")
    return deleted(client, "DELETE", f"/projects/{project_id}/webhooks/{webhook_id}")


@runtime.dispatch_errors
def do_rotate_webhook_secret(
    client: DispatchClient, project_id: int, webhook_id: int, confirm: bool = False
) -> dict[str, Any]:
    runtime.require_confirm(confirm, "rotate_webhook_secret")
    return write(
        client,
        "POST",
        f"/projects/{project_id}/webhooks/{webhook_id}/rotate-secret",
    )


@runtime.dispatch_errors
def do_test_webhook(client: DispatchClient, project_id: int, webhook_id: int) -> dict[str, Any]:
    return write(client, "POST", f"/projects/{project_id}/webhooks/{webhook_id}/test")


@runtime.dispatch_errors
def do_list_webhook_deliveries(
    client: DispatchClient,
    project_id: int,
    webhook_id: int,
    page: int = 1,
    limit: int = 50,
) -> ListResult:
    return paged_offset(
        client,
        "GET",
        f"/projects/{project_id}/webhooks/{webhook_id}/deliveries",
        page=page,
        limit=limit,
    )


@runtime.dispatch_errors
def do_get_webhook_delivery(
    client: DispatchClient, project_id: int, webhook_id: int, delivery_id: int
) -> dict[str, object]:
    return one(
        client,
        "GET",
        f"/projects/{project_id}/webhooks/{webhook_id}/deliveries/{delivery_id}",
    )


@runtime.dispatch_errors
def do_replay_webhook_delivery(
    client: DispatchClient, project_id: int, webhook_id: int, delivery_id: int
) -> dict[str, Any]:
    return write(
        client,
        "POST",
        f"/projects/{project_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/replay",
    )


# --- read tools (registered at import) -----------------------------------------


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_webhooks(project_id: ProjectId, page: Page = 1, limit: Limit = 50) -> ListResult:
    """List a project's outbound webhook subscriptions (project admin+)."""
    return do_list_webhooks(runtime.get_client(), project_id, page, limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_webhook(project_id: ProjectId, webhook_id: WebhookId) -> dict[str, object]:
    """Get one webhook subscription (never includes its signing secret)."""
    return do_get_webhook(runtime.get_client(), project_id, webhook_id)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def list_webhook_deliveries(
    project_id: ProjectId,
    webhook_id: WebhookId,
    page: Page = 1,
    limit: Limit = 50,
) -> ListResult:
    """List a subscription's delivery log, newest first (project admin+)."""
    return do_list_webhook_deliveries(runtime.get_client(), project_id, webhook_id, page, limit)


@runtime.mcp.tool(annotations=runtime.READ_ONLY)
def get_webhook_delivery(
    project_id: ProjectId, webhook_id: WebhookId, delivery_id: DeliveryId
) -> dict[str, object]:
    """Get one delivery with its stored JSON payload and response metadata."""
    return do_get_webhook_delivery(runtime.get_client(), project_id, webhook_id, delivery_id)


# --- write tools (registered by register_writes) -------------------------------


def _register_create_webhook() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def create_webhook(
        project_id: ProjectId,
        url: str,
        event_types: EventTypes,
        is_active: bool = True,
    ) -> dict[str, Any]:
        """Create a webhook; the HMAC signing secret is returned exactly once."""
        return do_create_webhook(runtime.get_client(), project_id, url, event_types, is_active)


def _register_update_webhook() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def update_webhook(
        project_id: ProjectId,
        webhook_id: WebhookId,
        url: str | None = None,
        event_types: EventTypes | None = None,
        is_active: bool | None = None,
    ) -> dict[str, Any]:
        """Update a webhook; omitted (None) fields stay unchanged."""
        return do_update_webhook(
            runtime.get_client(),
            project_id,
            webhook_id,
            url=url,
            event_types=event_types,
            is_active=is_active,
        )


def _register_delete_webhook() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def delete_webhook(
        project_id: ProjectId, webhook_id: WebhookId, confirm: Confirm = False
    ) -> DeletedResult:
        """Delete a webhook and its delivery log (requires confirm=true)."""
        return do_delete_webhook(runtime.get_client(), project_id, webhook_id, confirm)


def _register_rotate_webhook_secret() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_DESTRUCTIVE)
    def rotate_webhook_secret(
        project_id: ProjectId, webhook_id: WebhookId, confirm: Confirm = False
    ) -> dict[str, Any]:
        """Replace the signing secret and return it once (requires confirm=true)."""
        return do_rotate_webhook_secret(runtime.get_client(), project_id, webhook_id, confirm)


def _register_test_webhook() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def test_webhook(project_id: ProjectId, webhook_id: WebhookId) -> dict[str, Any]:
        """Queue a test delivery so a receiver can verify its signature check."""
        return do_test_webhook(runtime.get_client(), project_id, webhook_id)


def _register_replay_webhook_delivery() -> None:
    @runtime.mcp.tool(annotations=runtime.WRITE_SAFE)
    def replay_webhook_delivery(
        project_id: ProjectId, webhook_id: WebhookId, delivery_id: DeliveryId
    ) -> dict[str, Any]:
        """Queue a fresh copy of a past delivery's exact payload."""
        return do_replay_webhook_delivery(runtime.get_client(), project_id, webhook_id, delivery_id)


_WRITE_REGISTRARS = (
    _register_create_webhook,
    _register_update_webhook,
    _register_delete_webhook,
    _register_rotate_webhook_secret,
    _register_test_webhook,
    _register_replay_webhook_delivery,
)


def register_writes() -> None:
    """Register this domain's write tools (idempotency is handled centrally)."""
    for register in _WRITE_REGISTRARS:
        register()


__all__ = [
    "DeliveryId",
    "EventTypes",
    "WebhookId",
    "do_create_webhook",
    "do_delete_webhook",
    "do_get_webhook",
    "do_get_webhook_delivery",
    "do_list_webhook_deliveries",
    "do_list_webhooks",
    "do_replay_webhook_delivery",
    "do_rotate_webhook_secret",
    "do_test_webhook",
    "do_update_webhook",
    "get_webhook",
    "get_webhook_delivery",
    "list_webhook_deliveries",
    "list_webhooks",
    "register_writes",
]

"""Webhook HTTP routes: project-scoped subscription CRUD and delivery log.

Handlers only translate FastAPI parameters into service calls; authorization
(project admin+ for every route), SSRF validation, secret encryption and the
404-for-invisible-project rule live in app.services.webhooks. Secrets are
write-only: create/rotate return the plaintext once, every other response
carries `secret_set` instead.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.webhooks import (
    WebhookDeliveryDetail,
    WebhookDeliveryRead,
    WebhookSubscriptionCreate,
    WebhookSubscriptionCreated,
    WebhookSubscriptionPatch,
    WebhookSubscriptionRead,
)
from app.services import webhooks as webhook_service

router = APIRouter(tags=["webhooks"])


@router.get(
    "/projects/{project_id}/webhooks",
    response_model=Items[WebhookSubscriptionRead],
)
async def list_webhooks(
    project_id: int, db: DbSession, current: Caller
) -> Items[WebhookSubscriptionRead]:
    """List a project's webhook subscriptions (project admin+)."""
    return await webhook_service.list_subscriptions(db, current.user, project_id)


@router.post(
    "/projects/{project_id}/webhooks",
    response_model=WebhookSubscriptionCreated,
    status_code=201,
)
async def create_webhook(
    project_id: int,
    payload: WebhookSubscriptionCreate,
    request: Request,
    db: DbSession,
    current: Caller,
) -> WebhookSubscriptionCreated:
    """Create a webhook; the HMAC secret is returned exactly once."""
    settings = request.app.state.settings
    return await webhook_service.create_subscription(
        db,
        current.user,
        project_id,
        payload,
        settings_key=settings.settings_key,
        allow_private_targets=settings.webhook_allow_private_targets,
        allowed_hosts=tuple(settings.webhook_allowed_hosts),
    )


@router.get(
    "/projects/{project_id}/webhooks/{webhook_id}",
    response_model=WebhookSubscriptionRead,
)
async def get_webhook(
    project_id: int, webhook_id: int, db: DbSession, current: Caller
) -> WebhookSubscriptionRead:
    """One subscription (project admin+; other projects' ids are 404)."""
    return await webhook_service.get_subscription(db, current.user, project_id, webhook_id)


@router.patch(
    "/projects/{project_id}/webhooks/{webhook_id}",
    response_model=WebhookSubscriptionRead,
)
async def update_webhook(
    project_id: int,
    webhook_id: int,
    payload: WebhookSubscriptionPatch,
    request: Request,
    db: DbSession,
    current: Caller,
) -> WebhookSubscriptionRead:
    """Update URL, event types or the active flag (project admin+)."""
    settings = request.app.state.settings
    return await webhook_service.update_subscription(
        db,
        current.user,
        project_id,
        webhook_id,
        payload,
        allow_private_targets=settings.webhook_allow_private_targets,
        allowed_hosts=tuple(settings.webhook_allowed_hosts),
    )


@router.delete("/projects/{project_id}/webhooks/{webhook_id}", status_code=204)
async def delete_webhook(
    project_id: int, webhook_id: int, db: DbSession, current: Caller
) -> Response:
    """Delete a subscription and its delivery log (project admin+)."""
    await webhook_service.delete_subscription(db, current.user, project_id, webhook_id)
    return Response(status_code=204)


@router.post(
    "/projects/{project_id}/webhooks/{webhook_id}/rotate-secret",
    response_model=WebhookSubscriptionCreated,
)
async def rotate_webhook_secret(
    project_id: int,
    webhook_id: int,
    request: Request,
    db: DbSession,
    current: Caller,
) -> WebhookSubscriptionCreated:
    """Replace the HMAC secret; the new plaintext is returned once."""
    return await webhook_service.rotate_secret(
        db,
        current.user,
        project_id,
        webhook_id,
        settings_key=request.app.state.settings.settings_key,
    )


@router.post(
    "/projects/{project_id}/webhooks/{webhook_id}/test",
    response_model=WebhookDeliveryRead,
    status_code=201,
)
async def test_webhook(
    project_id: int, webhook_id: int, db: DbSession, current: Caller
) -> WebhookDeliveryRead:
    """Queue a `webhook.test` delivery for this subscription (project admin+)."""
    return await webhook_service.create_test_delivery(db, current.user, project_id, webhook_id)


@router.get(
    "/projects/{project_id}/webhooks/{webhook_id}/deliveries",
    response_model=Items[WebhookDeliveryRead],
)
async def list_webhook_deliveries(
    project_id: int,
    webhook_id: int,
    db: DbSession,
    current: Caller,
    limit: int = 50,
    offset: int = 0,
) -> Items[WebhookDeliveryRead]:
    """Newest-first delivery log for one subscription (project admin+)."""
    return await webhook_service.list_deliveries(
        db, current.user, project_id, webhook_id, limit=limit, offset=offset
    )


@router.get(
    "/projects/{project_id}/webhooks/{webhook_id}/deliveries/{delivery_id}",
    response_model=WebhookDeliveryDetail,
)
async def get_webhook_delivery(
    project_id: int,
    webhook_id: int,
    delivery_id: int,
    db: DbSession,
    current: Caller,
) -> WebhookDeliveryDetail:
    """One delivery with its stored payload (project admin+)."""
    return await webhook_service.get_delivery(db, current.user, project_id, webhook_id, delivery_id)


@router.post(
    "/projects/{project_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/replay",
    response_model=WebhookDeliveryRead,
    status_code=201,
)
async def replay_webhook_delivery(
    project_id: int,
    webhook_id: int,
    delivery_id: int,
    db: DbSession,
    current: Caller,
) -> WebhookDeliveryRead:
    """Queue a fresh copy of a past delivery's exact payload (project admin+)."""
    return await webhook_service.replay_delivery(
        db, current.user, project_id, webhook_id, delivery_id
    )

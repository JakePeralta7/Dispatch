"""Web-push configuration and per-device subscription endpoints.

The caller manages only their own devices: the list never returns endpoints or
encryption keys (just the push service origin and labels), and deleting an
endpoint that is not yours is indistinguishable from deleting an unknown one
(204, nothing removed). The VAPID public key is exposed; the private key stays
write-only in the settings store and is never serialized here.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Request, Response

from app.api.deps import Caller, DbSession
from app.config import Settings
from app.models import PushSubscription
from app.schemas.common import Items
from app.schemas.notifications import (
    PushConfigRead,
    PushSubscriptionCreate,
    PushSubscriptionRead,
)
from app.services import web_push

router = APIRouter(tags=["push"])


def _settings(request: Request) -> Settings:
    current: Settings | None = getattr(request.app.state, "settings", None)
    return current if current is not None else Settings()


def _read(row: PushSubscription) -> PushSubscriptionRead:
    return PushSubscriptionRead(
        id=row.id,
        endpoint_origin=web_push.endpoint_origin(row.endpoint),
        device_label=row.device_label,
        user_agent=row.user_agent,
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_used_at=row.last_used_at,
    )


@router.get("/push/config", response_model=PushConfigRead)
async def read_push_config(request: Request, current: Caller) -> PushConfigRead:
    """Whether web push is enabled and the public VAPID key to subscribe with."""
    settings = _settings(request)
    if not web_push.web_push_ready(settings):
        return PushConfigRead(enabled=False, public_key=None)
    return PushConfigRead(enabled=True, public_key=settings.web_push_vapid_public_key)


@router.get("/push/subscriptions", response_model=Items[PushSubscriptionRead])
async def list_push_subscriptions(db: DbSession, current: Caller) -> Items[PushSubscriptionRead]:
    """The caller's registered devices (origin and labels only)."""
    rows = await web_push.list_subscriptions(db, current.user.id)
    return Items(items=[_read(row) for row in rows])


@router.post("/push/subscriptions", response_model=PushSubscriptionRead, status_code=201)
async def create_push_subscription(
    payload: PushSubscriptionCreate,
    request: Request,
    db: DbSession,
    current: Caller,
) -> PushSubscriptionRead:
    """Register this browser's push endpoint (idempotent per endpoint)."""
    settings = _settings(request)
    row = await web_push.register_subscription(
        db,
        current.user,
        endpoint=payload.endpoint,
        p256dh=payload.keys.p256dh,
        auth=payload.keys.auth,
        device_label=payload.device_label,
        user_agent=payload.user_agent or request.headers.get("user-agent"),
        settings=settings,
    )
    return _read(row)


@router.delete("/push/subscriptions", status_code=204)
async def delete_push_subscription(
    db: DbSession,
    current: Caller,
    endpoint: Annotated[
        str,
        Header(
            alias="X-Push-Endpoint",
            min_length=1,
            max_length=web_push.PUSH_ENDPOINT_MAX_LENGTH,
        ),
    ],
) -> Response:
    """Remove the caller's subscription for one endpoint (idempotent).

    The endpoint travels in a header, not the URL: it is a device capability
    and query strings are exactly what proxies and access logs record.
    """
    await web_push.remove_subscription(db, current.user.id, endpoint)
    return Response(status_code=204)


@router.delete("/push/subscriptions/{subscription_id}", status_code=204)
async def delete_push_subscription_by_id(
    subscription_id: int, db: DbSession, current: Caller
) -> Response:
    """Remove one of the caller's devices by id (someone else's is a no-op)."""
    await web_push.remove_subscription_by_id(db, current.user.id, subscription_id)
    return Response(status_code=204)

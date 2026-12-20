"""Webhook subscription and delivery-log models.

Subscription reads never carry the HMAC secret: `secret_set` reports whether
one is stored, and the one-time plaintext appears only in the create/rotate
response (`WebhookSubscriptionCreated`). Delivery summaries omit the stored
payload; the detail model includes it for debugging and replay.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, cast

from pydantic import BaseModel, Field, StringConstraints

from app.models import WebhookDelivery, WebhookSubscription
from app.vocabularies import WEBHOOK_EVENT_TYPES, WebhookEventType

WebhookUrl = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
EventTypeList = Annotated[
    list[WebhookEventType], Field(min_length=1, max_length=len(WEBHOOK_EVENT_TYPES))
]


class WebhookSubscriptionCreate(BaseModel):
    url: WebhookUrl
    event_types: EventTypeList
    is_active: bool = True


class WebhookSubscriptionPatch(BaseModel):
    url: WebhookUrl | None = None
    event_types: EventTypeList | None = None
    is_active: bool | None = None


class WebhookSubscriptionRead(BaseModel):
    id: int
    project_id: int
    url: str
    event_types: list[WebhookEventType]
    is_active: bool
    secret_set: bool
    created_by_id: int | None
    created_at: datetime
    updated_at: datetime


class WebhookSubscriptionCreated(WebhookSubscriptionRead):
    """Create/rotate response: the only place the secret plaintext appears."""

    secret: str


class WebhookDeliveryRead(BaseModel):
    id: int
    subscription_id: int
    activity_id: int | None
    event_type: str
    status: str
    attempt_count: int
    next_attempt_at: datetime
    last_attempt_at: datetime | None
    delivered_at: datetime | None
    response_status: int | None
    response_body: str | None
    error: str | None
    replay_of_id: int | None
    created_at: datetime
    updated_at: datetime


class WebhookDeliveryDetail(WebhookDeliveryRead):
    payload: dict[str, object]


def webhook_subscription_read(row: WebhookSubscription) -> WebhookSubscriptionRead:
    return WebhookSubscriptionRead(
        id=row.id,
        project_id=row.project_id,
        url=row.url,
        event_types=[cast(WebhookEventType, value) for value in row.event_types],
        is_active=row.is_active,
        secret_set=bool(row.secret_ciphertext),
        created_by_id=row.created_by_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def webhook_subscription_created(
    row: WebhookSubscription, secret: str
) -> WebhookSubscriptionCreated:
    base = webhook_subscription_read(row)
    return WebhookSubscriptionCreated(**base.model_dump(), secret=secret)


def webhook_delivery_read(row: WebhookDelivery) -> WebhookDeliveryRead:
    return WebhookDeliveryRead(
        id=row.id,
        subscription_id=row.subscription_id,
        activity_id=row.activity_id,
        event_type=row.event_type,
        status=row.status,
        attempt_count=row.attempt_count,
        next_attempt_at=row.next_attempt_at,
        last_attempt_at=row.last_attempt_at,
        delivered_at=row.delivered_at,
        response_status=row.response_status,
        response_body=row.response_body,
        error=row.error,
        replay_of_id=row.replay_of_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def webhook_delivery_detail(row: WebhookDelivery) -> WebhookDeliveryDetail:
    base = webhook_delivery_read(row)
    return WebhookDeliveryDetail(**base.model_dump(), payload=dict(row.payload))

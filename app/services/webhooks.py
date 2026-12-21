"""Webhook subscription service, event outbox writer and delivery log reads.

Subscriptions are project-scoped and managed by project admins (viewers and
members get the usual 403; an invisible project is 404). The HMAC secret is
generated server-side, stored only as Fernet ciphertext and returned exactly
once (create/rotate).

The outbox is fed from the existing in-process event bus: `WebhookOutbox` is
subscribed next to the WebSocket manager, and for every committed activity
event it maps the activity verb to a webhook event type, matches active
subscriptions for the project and inserts one pending `webhook_delivery` row
per subscription. The delivery itself is done by
app.webhook_delivery.`dispatch_loop`.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from datetime import datetime
from typing import cast

from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.errors import AppError, conflict, not_found, validation_error
from app.events import ActivityEvent
from app.models import ActivityEvent as ActivityEventRow
from app.models import User, WebhookDelivery, WebhookSubscription, utcnow
from app.schemas.common import Items
from app.schemas.webhooks import (
    WebhookDeliveryDetail,
    WebhookDeliveryRead,
    WebhookSubscriptionCreate,
    WebhookSubscriptionCreated,
    WebhookSubscriptionPatch,
    WebhookSubscriptionRead,
    webhook_delivery_detail,
    webhook_delivery_read,
    webhook_subscription_created,
    webhook_subscription_read,
)
from app.services.authz import require_project_role
from app.services.settings_crypto import (
    SettingsCryptoError,
    encrypt_secret,
)
from app.vocabularies import WEBHOOK_EVENT_TYPES, WebhookEventType
from app.webhook_delivery import WebhookUrlError, validate_webhook_url

logger = logging.getLogger("dispatch.webhooks")

__all__ = [
    "MAX_SUBSCRIPTIONS_PER_PROJECT",
    "WebhookOutbox",
    "create_subscription",
    "create_test_delivery",
    "delete_subscription",
    "enqueue_activity_deliveries",
    "event_type_for_verb",
    "get_delivery",
    "get_subscription",
    "list_deliveries",
    "list_subscriptions",
    "replay_delivery",
    "rotate_secret",
    "update_subscription",
]

#: Guardrail so one project cannot grow an unbounded outbox fan-out.
MAX_SUBSCRIPTIONS_PER_PROJECT = 100

#: Activity verb -> webhook event type. Unmapped verbs are not delivered.
_ACTIVITY_EVENT_TYPES: dict[str, str] = {
    "task.created": "task.created",
    "task.field_changed": "task.updated",
    "task.moved": "task.moved",
    "task.deleted": "task.deleted",
    "task.restored": "task.restored",
    "task.tag_added": "task.updated",
    "task.tag_removed": "task.updated",
    "task.watcher_added": "task.updated",
    "task.watcher_removed": "task.updated",
    # Multiple assignees (E17): every assignee verb is a task update.
    "task.assignee_added": "task.updated",
    "task.assignee_removed": "task.updated",
    "task.assignee_primary_changed": "task.updated",
    "task.relation_added": "task.updated",
    "task.relation_removed": "task.updated",
    # Dependencies (EAB-94): becoming unblocked is a task update.
    "task.unblocked": "task.updated",
    # Recurrence (EAB-89) mutates the task's scheduling fields.
    "task.recurrence_changed": "task.updated",
    "task.recurrence_removed": "task.updated",
    # Approvals (EAB-103): dedicated events so integrations can react to a
    # sign-off request or decision without diffing generic task updates.
    "task.approval_requested": "task.approval_requested",
    "task.approval_approved": "task.approval_decided",
    "task.approval_changes_requested": "task.approval_decided",
    "task.approval_rejected": "task.approval_decided",
    "task.approval_cancelled": "task.approval_cancelled",
    "comment.added": "comment.created",
    "comment.edited": "comment.updated",
    "comment.deleted": "comment.deleted",
    # Collaboration verbs added on main after this branch was cut. Mapped
    # here so the outbox delivers them as soon as they appear.
    "comment.mentioned": "comment.mentioned",
    "comment.resolved": "comment.resolved",
    "comment.unresolved": "comment.unresolved",
    "attachment.added": "attachment.created",
    "attachment.deleted": "attachment.deleted",
    "project.updated": "project.updated",
    "project.archived": "project.archived",
    # Project overview and status updates (EAB-98): overview/resource edits are
    # ordinary project updates; every status-update write notifies subscribers
    # through the single project.status_updated event type.
    "project.overview_updated": "project.updated",
    "project.resource_added": "project.updated",
    "project.resource_updated": "project.updated",
    "project.resource_removed": "project.updated",
    "project.resources_reordered": "project.updated",
    "project.status_update_created": "project.status_updated",
    "project.status_update_edited": "project.status_updated",
    "project.status_update_deleted": "project.status_updated",
    # project.deleted is deliberately unmapped: the subscriptions are removed
    # with the project, so no subscription could receive the event.
    "project.imported": "project.imported",
    # project.created_from_template is deliberately unmapped: there is no
    # project.created event type, and every task the instantiation creates
    # already emits task.created. The activity log still records the verb.
    "status.created": "status.created",
    "status.updated": "status.updated",
    "status.deleted": "status.deleted",
    # Automation rules (EAB-91) emit their own activity verbs; subscribers
    # can receive firings and failures like any other project event.
    "automation.rule_fired": "automation.rule_fired",
    "automation.rule_failed": "automation.rule_failed",
    # Forms (EAB-92): one delivered event per accepted public/internal
    # submission; the payload carries the form and submission ids.
    "form.submitted": "form.submitted",
}

_VALID_EVENT_TYPES = frozenset(WEBHOOK_EVENT_TYPES)


def event_type_for_verb(verb: str) -> str | None:
    """Map a committed activity verb to its webhook event type."""
    return _ACTIVITY_EVENT_TYPES.get(verb)


def _settings_key_missing() -> AppError:
    return AppError(
        "settings_key_missing",
        "Settings encryption key is not configured.",
        503,
        fields={
            "url": [
                "DISPATCH_SETTINGS_KEY is not configured on the server; "
                "webhook secrets cannot be stored."
            ]
        },
    )


def _invalid_url(detail: str) -> AppError:
    return validation_error("invalid_webhook_url", "Webhook URL is invalid.", "url", detail)


async def _validate_target(
    url: str,
    *,
    allow_private_targets: bool,
    allowed_hosts: tuple[str, ...],
) -> str:
    try:
        return await validate_webhook_url(
            url,
            allow_private_targets=allow_private_targets,
            allowed_hosts=allowed_hosts,
        )
    except WebhookUrlError as exc:
        raise _invalid_url(str(exc)) from None


def _normalized_event_types(values: list[str]) -> list[WebhookEventType]:
    seen: list[WebhookEventType] = []
    for value in values:
        if value not in _VALID_EVENT_TYPES:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "event_types",
                f"Unknown event type: {value}.",
            )
        typed = cast(WebhookEventType, value)
        if typed not in seen:
            seen.append(typed)
    if not seen:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "event_types",
            "Choose at least one event type.",
        )
    return seen


def _inactive_webhook() -> AppError:
    return conflict(
        "webhook_inactive",
        "This webhook is disabled; enable it before queueing deliveries.",
    )


async def _own_subscription(
    db: AsyncSession, project_id: int, webhook_id: int
) -> WebhookSubscription:
    row = await db.scalar(
        select(WebhookSubscription).where(
            WebhookSubscription.id == webhook_id,
            WebhookSubscription.project_id == project_id,
        )
    )
    if row is None:
        raise not_found("Webhook")
    return row


async def list_subscriptions(
    db: AsyncSession, user: User, project_id: int
) -> Items[WebhookSubscriptionRead]:
    """List a project's webhook subscriptions (project admin+)."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    rows = (
        await db.scalars(
            select(WebhookSubscription)
            .where(WebhookSubscription.project_id == project.id)
            .order_by(WebhookSubscription.id)
        )
    ).all()
    return Items(items=[webhook_subscription_read(row) for row in rows])


async def get_subscription(
    db: AsyncSession, user: User, project_id: int, webhook_id: int
) -> WebhookSubscriptionRead:
    """One subscription (project admin+; other projects' ids are 404)."""
    await require_project_role(db, user, project_id, "admin")
    row = await _own_subscription(db, project_id, webhook_id)
    return webhook_subscription_read(row)


async def create_subscription(
    db: AsyncSession,
    user: User,
    project_id: int,
    payload: WebhookSubscriptionCreate,
    *,
    settings_key: str | SecretStr | None,
    allow_private_targets: bool,
    allowed_hosts: tuple[str, ...],
) -> WebhookSubscriptionCreated:
    """Create a subscription; the generated secret is returned once."""
    project, _ = await require_project_role(db, user, project_id, "admin")
    count = await db.scalar(
        select(func.count())
        .select_from(WebhookSubscription)
        .where(WebhookSubscription.project_id == project.id)
    )
    if (count or 0) >= MAX_SUBSCRIPTIONS_PER_PROJECT:
        raise conflict(
            "webhook_limit",
            f"A project can have at most {MAX_SUBSCRIPTIONS_PER_PROJECT} webhooks.",
        )
    url = await _validate_target(
        payload.url,
        allow_private_targets=allow_private_targets,
        allowed_hosts=allowed_hosts,
    )
    event_types = _normalized_event_types(list(payload.event_types))
    secret = secrets.token_urlsafe(32)
    try:
        ciphertext = encrypt_secret(secret, settings_key)
    except SettingsCryptoError:
        raise _settings_key_missing() from None
    row = WebhookSubscription(
        project_id=project.id,
        url=url,
        secret_ciphertext=ciphertext,
        event_types=list(event_types),
        is_active=payload.is_active,
        created_by_id=user.id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return webhook_subscription_created(row, secret)


async def update_subscription(
    db: AsyncSession,
    user: User,
    project_id: int,
    webhook_id: int,
    payload: WebhookSubscriptionPatch,
    *,
    allow_private_targets: bool,
    allowed_hosts: tuple[str, ...],
) -> WebhookSubscriptionRead:
    """Update URL, event types or active flag (project admin+)."""
    await require_project_role(db, user, project_id, "admin")
    row = await _own_subscription(db, project_id, webhook_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("url") is not None:
        row.url = await _validate_target(
            data["url"],
            allow_private_targets=allow_private_targets,
            allowed_hosts=allowed_hosts,
        )
    if data.get("event_types") is not None:
        row.event_types = list(_normalized_event_types(list(data["event_types"])))
    if data.get("is_active") is not None:
        row.is_active = bool(data["is_active"])
        if not row.is_active:
            # Queued deliveries for a switched-off endpoint are dead letters,
            # not silent no-ops: the log keeps why.
            await db.execute(
                update(WebhookDelivery)
                .where(
                    WebhookDelivery.subscription_id == row.id,
                    WebhookDelivery.status == "pending",
                )
                .values(status="dead_letter", error="subscription deactivated")
            )
    await db.commit()
    await db.refresh(row)
    return webhook_subscription_read(row)


async def rotate_secret(
    db: AsyncSession,
    user: User,
    project_id: int,
    webhook_id: int,
    *,
    settings_key: str | SecretStr | None,
) -> WebhookSubscriptionCreated:
    """Replace the HMAC secret; the new plaintext is returned once."""
    await require_project_role(db, user, project_id, "admin")
    row = await _own_subscription(db, project_id, webhook_id)
    secret = secrets.token_urlsafe(32)
    try:
        row.secret_ciphertext = encrypt_secret(secret, settings_key)
    except SettingsCryptoError:
        raise _settings_key_missing() from None
    await db.commit()
    await db.refresh(row)
    return webhook_subscription_created(row, secret)


async def delete_subscription(
    db: AsyncSession, user: User, project_id: int, webhook_id: int
) -> None:
    """Delete a subscription and (by cascade) its delivery log."""
    await require_project_role(db, user, project_id, "admin")
    row = await _own_subscription(db, project_id, webhook_id)
    await db.delete(row)
    await db.commit()


async def list_deliveries(
    db: AsyncSession,
    user: User,
    project_id: int,
    webhook_id: int,
    *,
    limit: int = 50,
    offset: int = 0,
) -> Items[WebhookDeliveryRead]:
    """Newest-first delivery log for one subscription (project admin+)."""
    await require_project_role(db, user, project_id, "admin")
    await _own_subscription(db, project_id, webhook_id)
    rows = (
        await db.scalars(
            select(WebhookDelivery)
            .where(WebhookDelivery.subscription_id == webhook_id)
            .order_by(WebhookDelivery.id.desc())
            .limit(min(max(limit, 1), 200))
            .offset(max(offset, 0))
        )
    ).all()
    return Items(items=[webhook_delivery_read(row) for row in rows])


async def get_delivery(
    db: AsyncSession, user: User, project_id: int, webhook_id: int, delivery_id: int
) -> WebhookDeliveryDetail:
    """One delivery with its stored payload (project admin+)."""
    await require_project_role(db, user, project_id, "admin")
    await _own_subscription(db, project_id, webhook_id)
    row = await db.scalar(
        select(WebhookDelivery).where(
            WebhookDelivery.id == delivery_id,
            WebhookDelivery.subscription_id == webhook_id,
        )
    )
    if row is None:
        raise not_found("Webhook delivery")
    return webhook_delivery_detail(row)


async def replay_delivery(
    db: AsyncSession, user: User, project_id: int, webhook_id: int, delivery_id: int
) -> WebhookDeliveryRead:
    """Queue a fresh copy of a past delivery's exact payload."""
    await require_project_role(db, user, project_id, "admin")
    subscription = await _own_subscription(db, project_id, webhook_id)
    if not subscription.is_active:
        raise _inactive_webhook()
    original = await db.scalar(
        select(WebhookDelivery).where(
            WebhookDelivery.id == delivery_id,
            WebhookDelivery.subscription_id == subscription.id,
        )
    )
    if original is None:
        raise not_found("Webhook delivery")
    replay = WebhookDelivery(
        subscription_id=subscription.id,
        activity_id=original.activity_id,
        event_type=original.event_type,
        payload=dict(original.payload),
        status="pending",
        attempt_count=0,
        next_attempt_at=utcnow(),
        replay_of_id=original.id,
    )
    db.add(replay)
    await db.commit()
    await db.refresh(replay)
    return webhook_delivery_read(replay)


async def create_test_delivery(
    db: AsyncSession, user: User, project_id: int, webhook_id: int
) -> WebhookDeliveryRead:
    """Queue a `webhook.test` delivery so an operator can verify a receiver."""
    await require_project_role(db, user, project_id, "admin")
    subscription = await _own_subscription(db, project_id, webhook_id)
    if not subscription.is_active:
        raise _inactive_webhook()
    now = utcnow()
    payload = {
        "event": "webhook.test",
        "activity_id": None,
        "activity_verb": None,
        "project_id": subscription.project_id,
        "task_id": None,
        "actor_id": user.id,
        "changes": None,
        "occurred_at": now.isoformat(),
    }
    row = WebhookDelivery(
        subscription_id=subscription.id,
        activity_id=None,
        event_type="webhook.test",
        payload=payload,
        status="pending",
        attempt_count=0,
        next_attempt_at=now,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return webhook_delivery_read(row)


def _payload_for(
    event: ActivityEvent, activity: ActivityEventRow | None, event_type: str
) -> dict[str, object]:
    occurred_at: datetime = activity.created_at if activity is not None else utcnow()
    actor_id = activity.actor_id if activity is not None else None
    return {
        "event": event_type,
        "activity_id": event.activity_id,
        "activity_verb": event.verb,
        "project_id": event.project_id,
        "task_id": event.task_id,
        "actor_id": actor_id,
        "changes": event.changes,
        "occurred_at": occurred_at.isoformat(),
    }


async def enqueue_activity_deliveries(db: AsyncSession, event: ActivityEvent) -> int:
    """Insert pending deliveries for one committed activity event.

    Returns the number of rows inserted. Unmapped verbs and project-less
    events (system actions) enqueue nothing.
    """
    event_type = event_type_for_verb(event.verb)
    if event_type is None or event.project_id is None:
        return 0
    subscriptions = (
        await db.scalars(
            select(WebhookSubscription).where(
                WebhookSubscription.project_id == event.project_id,
                WebhookSubscription.is_active.is_(True),
            )
        )
    ).all()
    matching = [
        subscription
        for subscription in subscriptions
        if isinstance(subscription.event_types, list) and event_type in subscription.event_types
    ]
    if not matching:
        return 0
    activity = await db.get(ActivityEventRow, event.activity_id)
    payload = _payload_for(event, activity, event_type)
    now = utcnow()
    # One statement, no per-subscription pre-check round trips, and a
    # concurrent double publish loses the conflict per row instead of
    # rolling back the whole enqueue batch (the outbox swallows errors, so a
    # rollback would silently lose every delivery for this event).
    statement = (
        pg_insert(WebhookDelivery)
        .values(
            [
                {
                    "subscription_id": subscription.id,
                    "activity_id": event.activity_id,
                    "event_type": event_type,
                    "payload": dict(payload),
                    "status": "pending",
                    "attempt_count": 0,
                    "next_attempt_at": now,
                }
                for subscription in matching
            ]
        )
        .on_conflict_do_nothing(
            index_elements=[
                WebhookDelivery.subscription_id,
                WebhookDelivery.activity_id,
            ],
            index_where=text("activity_id IS NOT NULL AND replay_of_id IS NULL"),
        )
        .returning(WebhookDelivery.id)
    )
    inserted_ids = (await db.scalars(statement)).all()
    return len(inserted_ids)


class WebhookOutbox:
    """Event-bus subscriber writing the durable outbox after each commit.

    Failures are logged and swallowed: the originating write already
    succeeded, and the bus isolates subscribers, so a broken outbox write
    must never surface as a request error.
    """

    def __init__(
        self,
        session_factory_resolver: Callable[[], async_sessionmaker[AsyncSession] | None],
    ) -> None:
        self._session_factory_resolver = session_factory_resolver

    async def __call__(self, event: ActivityEvent) -> None:
        # Never build a fallback engine here: without the lifespan-owned
        # factory (or a test-injected one) there is nothing to write to, and
        # a lazily created pool per app instance would leak connections.
        factory = self._session_factory_resolver()
        if factory is None:
            logger.debug(
                "webhook outbox skipped for activity %s: no session factory",
                event.activity_id,
            )
            return
        try:
            async with factory() as db:
                inserted = await enqueue_activity_deliveries(db, event)
                if inserted:
                    await db.commit()
                else:
                    await db.rollback()
        except Exception:  # noqa: BLE001 - never break the publishing request
            logger.exception("webhook outbox enqueue failed for activity %s", event.activity_id)

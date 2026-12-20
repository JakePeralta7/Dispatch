"""Outbound webhook subscriptions and their durable delivery outbox.

A subscription belongs to one project and carries a write-only HMAC secret
(Fernet ciphertext, never returned after creation/rotation), the event types
it wants and an active flag. `webhook_delivery` is both the outbox and the
delivery log: the event-bus subscriber inserts one pending row per matching
subscription after the activity commits, and the dispatcher claims due rows,
POSTs them signed, and records success, retry state or dead-letter.

Rows deliberately outlive their activity (no FK to `activity_event`): the
retention sweep must not erase the delivery log. Deleting a subscription
cascades its deliveries.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check, utcnow

#: Delivery lifecycle: queued/retrying, terminal success, terminal failure.
WEBHOOK_DELIVERY_STATUSES = ("pending", "succeeded", "dead_letter")


class WebhookSubscription(TimestampMixin, Base):
    """One project-scoped outbound webhook endpoint."""

    __tablename__ = "webhook_subscription"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(String(2000), nullable=False)
    # Fernet token text; plaintext exists only in the create/rotate response
    # and briefly in the dispatcher when signing one request.
    secret_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    event_types: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))

    __table_args__ = (Index("ix_webhook_subscription_project_id", "project_id"),)


class WebhookDelivery(TimestampMixin, Base):
    """Outbox row and delivery-log entry for one event/subscription pair."""

    __tablename__ = "webhook_delivery"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    subscription_id: Mapped[int] = mapped_column(
        ForeignKey("webhook_subscription.id", ondelete="CASCADE"), nullable=False
    )
    # No FK: activity is swept by retention while the delivery log stays.
    activity_id: Mapped[int | None] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default=text("'pending'")
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    # CASCADE, not SET NULL: a replay mirrors its original's activity id, and
    # nulling it on original deletion would collide with the partial unique
    # index on (subscription_id, activity_id) as soon as one original has two
    # replays -- wedging retention. Deleting the original deletes its replay
    # group atomically instead.
    replay_of_id: Mapped[int | None] = mapped_column(
        ForeignKey("webhook_delivery.id", ondelete="CASCADE")
    )

    __table_args__ = (
        CheckConstraint(enum_check("status", WEBHOOK_DELIVERY_STATUSES), name="status"),
        Index("ix_webhook_delivery_subscription_id_id", "subscription_id", "id"),
        Index("ix_webhook_delivery_due", "status", "next_attempt_at"),
        # Supports the retention age sweep's exact predicate
        # (status <> 'pending' AND created_at < cutoff).
        Index(
            "ix_webhook_delivery_finished_created_at",
            "created_at",
            postgresql_where=text("status <> 'pending'"),
        ),
        # One outbox row per committed activity and subscription. Replays
        # intentionally duplicate the payload, so they are excluded, and
        # NULL activity ids (test deliveries) never collide.
        Index(
            "uq_webhook_delivery_subscription_activity",
            "subscription_id",
            "activity_id",
            unique=True,
            postgresql_where=text("activity_id IS NOT NULL AND replay_of_id IS NULL"),
        ),
    )

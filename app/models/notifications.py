"""Notification preferences, durable notifications and the email delivery store.

E06 splits notification concerns deliberately:

* the in-app inbox stays **derived** from ``activity_event`` (unchanged), so
  assignment/watch changes apply retroactively by construction;
* ``notification`` is the durable, per-user record the email/digest pipeline
  needs (delivery state, digest batching, unsubscribe correlation). It is
  written best-effort next to the activity row and never replaces the inbox;
* ``notification_preference`` / ``notification_mute`` hold routing choices
  (including the per-user web-push switch);
* ``push_subscription`` stores one background-push endpoint per browser
  install (endpoint plus the client's p256dh/auth encryption keys), owned by
  its user and pruned when the push service reports it gone;
* ``email_outbox`` is the durable outbound message with retry bookkeeping,
  driven by the E09 scheduler (``email.send`` jobs) instead of a second loop;
* ``notification_unsubscribe_token`` and ``email_action_token`` store only
  SHA-256 hashes of bearer secrets (unsubscribe, password reset, invitation),
  with expiry and single-use state for the action tokens.

Rows are scoped to their owning user/task/project with ``ON DELETE CASCADE``
except audit references (actor, activity, user on outbox) which are SET NULL so
delivery history survives a deletion.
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
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, enum_check
from app.vocabularies import (
    DIGEST_CADENCES,
    EMAIL_ACTION_PURPOSES,
    EMAIL_OUTBOX_STATUSES,
    NOTIFICATION_TYPES,
)


class NotificationPreference(TimestampMixin, Base):
    """Per-user notification routing (one row per user, created on demand).

    ``digest_cadence`` is ``off`` (no email at all), ``immediate`` (one email
    per event), ``daily`` or ``weekly`` (batched into one digest). ``version``
    is the optimistic-concurrency token for the preferences API; a missing row
    means the defaults below.
    """

    __tablename__ = "notification_preference"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), primary_key=True
    )
    in_app_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    email_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    push_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    digest_cadence: Mapped[str] = mapped_column(
        String(16), nullable=False, default="daily", server_default="daily"
    )
    digest_hour: Mapped[int] = mapped_column(
        Integer, nullable=False, default=8, server_default=text("8")
    )
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="UTC", server_default="UTC"
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )

    __table_args__ = (
        CheckConstraint(enum_check("digest_cadence", DIGEST_CADENCES), name="digest_cadence"),
        CheckConstraint("digest_hour >= 0 AND digest_hour <= 23", name="digest_hour_range"),
        CheckConstraint("version >= 1", name="version_positive"),
    )


class NotificationMute(TimestampMixin, Base):
    """A muted project or task for one user (exactly one target per row)."""

    __tablename__ = "notification_mute"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"))

    __table_args__ = (
        CheckConstraint("num_nonnulls(project_id, task_id) = 1", name="single_target"),
        Index(
            "uq_notification_mute_user_project",
            "user_id",
            "project_id",
            unique=True,
            postgresql_where=text("project_id IS NOT NULL"),
        ),
        Index(
            "uq_notification_mute_user_task",
            "user_id",
            "task_id",
            unique=True,
            postgresql_where=text("task_id IS NOT NULL"),
        ),
    )


class Notification(TimestampMixin, Base):
    """Durable per-user notification record feeding email and digests.

    ``activity_id`` links back to the inbox-visible activity row; the partial
    unique index on ``(user_id, activity_id)`` makes event fan-out idempotent.
    ``read_at`` covers in-app consumers, ``emailed_at`` marks inclusion in an
    immediate email or a digest so a retried job never sends twice.
    """

    __tablename__ = "notification"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task.id", ondelete="CASCADE"))
    activity_id: Mapped[int | None] = mapped_column(
        ForeignKey("activity_event.id", ondelete="SET NULL")
    )
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    url_path: Mapped[str | None] = mapped_column(String(500))
    payload: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Set when a web-push job was enqueued (or the row was deliberately
    #: skipped) so the push scan never replays a notification.
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(enum_check("type", NOTIFICATION_TYPES), name="type"),
        Index("ix_notification_user_created", "user_id", "created_at"),
        Index("ix_notification_user_read", "user_id", "read_at"),
        Index("ix_notification_project_id", "project_id"),
        Index("ix_notification_task_id", "task_id"),
        Index(
            "uq_notification_user_activity",
            "user_id",
            "activity_id",
            unique=True,
            postgresql_where=text("activity_id IS NOT NULL"),
        ),
        # The immediate-email scan is global over a created_at window on
        # unemailed rows; this partial index serves that range (per-user reads
        # use ix_notification_user_created). Delivered history is excluded.
        Index(
            "ix_notification_unemailed_created",
            "created_at",
            postgresql_where=text("emailed_at IS NULL"),
        ),
        # Same shape for the web-push scan: fresh unpushed rows only.
        Index(
            "ix_notification_unpushed_created",
            "created_at",
            postgresql_where=text("pushed_at IS NULL"),
        ),
    )


class PushSubscription(TimestampMixin, Base):
    """One browser/device push endpoint owned by a user.

    ``endpoint`` is the push service capability URL the browser minted;
    ``p256dh``/``auth`` are the client's public key and auth secret used to
    encrypt the payload (RFC 8291). They are device material, not user
    credentials: never returned by the API, never logged, and deleted when
    the push service answers 404/410. ``endpoint`` is unique because the
    browser reuses one subscription per origin; a later user on the same
    browser profile takes it over instead of creating a duplicate.
    """

    __tablename__ = "push_subscription"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    p256dh: Mapped[str] = mapped_column(String(200), nullable=False)
    auth: Mapped[str] = mapped_column(String(100), nullable=False)
    device_label: Mapped[str | None] = mapped_column(String(100))
    user_agent: Mapped[str | None] = mapped_column(String(500))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )

    __table_args__ = (
        CheckConstraint("failure_count >= 0", name="failure_count_nonnegative"),
        UniqueConstraint("endpoint", name="uq_push_subscription_endpoint"),
        Index("ix_push_subscription_user_id", "user_id"),
    )


class NotificationUnsubscribeToken(TimestampMixin, Base):
    """SHA-256 of an unsubscribe bearer token (plaintext exists only in email).

    Tokens stay reusable until they expire (a user unsubscribing from one old
    message must not invalidate the footer of every other message), with
    ``used_at`` as the last-use timestamp for audit.
    """

    __tablename__ = "notification_unsubscribe_token"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_notification_unsubscribe_token_hash"),
        Index("ix_notification_unsubscribe_token_user", "user_id"),
    )


class EmailOutbox(TimestampMixin, Base):
    """Durable outbound email: rendered message plus retry/dead-letter state.

    Rendered subject/body are stored (not just the template context) so a
    retry sends exactly what was enqueued even after a template version bump;
    ``template_key``/``template_version`` keep the provenance for audit.
    ``idempotency_key`` is unique so a retried event fan-out cannot enqueue the
    same message twice. The E09 scheduler drives delivery: a scan enqueues an
    ``email.send`` job per due row and the handler advances the state machine.
    """

    __tablename__ = "email_outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id", ondelete="SET NULL"))
    to_address: Mapped[str] = mapped_column(String(320), nullable=False)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    body_html: Mapped[str | None] = mapped_column(Text)
    template_key: Mapped[str] = mapped_column(String(100), nullable=False)
    template_version: Mapped[int] = mapped_column(Integer, nullable=False)
    context: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default=text("5")
    )
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str | None] = mapped_column(String(200))

    __table_args__ = (
        CheckConstraint(enum_check("status", EMAIL_OUTBOX_STATUSES), name="status"),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        UniqueConstraint("idempotency_key", name="uq_email_outbox_idempotency_key"),
        Index("ix_email_outbox_status_next_attempt", "status", "next_attempt_at"),
        Index("ix_email_outbox_user_id", "user_id"),
    )


class EmailActionToken(TimestampMixin, Base):
    """Hashed single-use token for password reset or invitation emails.

    The plaintext token is only ever embedded in the outbound email; the row
    keeps its SHA-256, an expiry and a ``used_at`` stamp consulted under a row
    lock when the token is redeemed.
    """

    __tablename__ = "email_action_token"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(enum_check("purpose", EMAIL_ACTION_PURPOSES), name="purpose"),
        UniqueConstraint("token_hash", name="uq_email_action_token_hash"),
        Index("ix_email_action_token_user_purpose", "user_id", "purpose"),
    )

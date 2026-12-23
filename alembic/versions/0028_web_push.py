"""Web Push (VAPID) subscriptions for the installable PWA.

Additive migration on the 0027 head:

* ``push_subscription`` -- one browser push endpoint per device, owned by a
  user, with the client's ``p256dh``/``auth`` encryption keys, an optional
  device label/user-agent and failure bookkeeping. The endpoint is unique:
  a browser profile keeps one subscription per origin, so a later user on the
  same profile takes it over instead of duplicating it.
* ``notification_preference.push_enabled`` -- per-user web-push switch
  (default on; a device still has to subscribe explicitly).
* ``notification.pushed_at`` -- stamped when a push job is enqueued (or the
  row is deliberately skipped) so the push scan never replays an event. The
  partial index serves that scan exactly like ``ix_notification_unemailed_created``
  serves the email one; it is built in-transaction with a documented lint
  waiver because ``CONCURRENTLY`` deadlocks against a second starter waiting
  on the startup advisory lock, and startup migrations run before serving.

Downgrade drops the index, both columns and the table; existing email/in-app
routing is untouched (the push switch has no meaning without the feature).

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-23 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "push_subscription",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("p256dh", sa.String(length=200), nullable=False),
        sa.Column("auth", sa.String(length=100), nullable=False),
        sa.Column("device_label", sa.String(length=100), nullable=True),
        sa.Column("user_agent", sa.String(length=500), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("failure_count >= 0", name="failure_count_nonnegative"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("endpoint", name="uq_push_subscription_endpoint"),
    )
    op.create_index("ix_push_subscription_user_id", "push_subscription", ["user_id"])

    op.add_column(
        "notification_preference",
        sa.Column(
            "push_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
    )
    op.add_column(
        "notification", sa.Column("pushed_at", sa.DateTime(timezone=True), nullable=True)
    )
    # migration-lint: waive MIG009 -- startup-only single-replica migration; CREATE INDEX CONCURRENTLY deadlocks against a second starter idling in a transaction while it waits on the startup advisory lock (tests/test_db.py serialises two init_db calls), and the notification table is empty or small at upgrade time, before the app serves any write.
    op.create_index(
        "ix_notification_unpushed_created",
        "notification",
        ["created_at"],
        postgresql_where=sa.text("pushed_at IS NULL"),
    )


def downgrade() -> None:
    # Drop before the column it references; the table is small enough at
    # downgrade time that a plain (transactional) drop is fine.
    op.drop_index("ix_notification_unpushed_created", table_name="notification")
    op.drop_column("notification", "pushed_at")
    op.drop_column("notification_preference", "push_enabled")
    op.drop_index("ix_push_subscription_user_id", table_name="push_subscription")
    op.drop_table("push_subscription")

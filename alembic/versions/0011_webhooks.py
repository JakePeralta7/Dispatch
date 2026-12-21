"""Outbound webhook subscriptions and durable delivery outbox (expand).

Additive migration: creates `webhook_subscription` (project-scoped URL,
encrypted HMAC secret ciphertext, subscribed event types, active flag) and
`webhook_delivery` (the outbox AND delivery log: one row per event/
subscription pair with stored payload, attempt bookkeeping, response
metadata, replay link and a pending/succeeded/dead_letter state).

`activity_id` deliberately has no foreign key: the activity retention sweep
must not erase the delivery log. Deleting a subscription cascades deliveries.

Downgrade drops both new tables (nothing pre-existing is altered).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-20 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "webhook_subscription",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("url", sa.String(length=2000), nullable=False),
        sa.Column("secret_ciphertext", sa.Text(), nullable=False),
        sa.Column(
            "event_types",
            JSONB,
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_webhook_subscription_project_id",
        "webhook_subscription",
        ["project_id"],
        unique=False,
    )

    op.create_table(
        "webhook_delivery",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("subscription_id", sa.Integer(), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "attempt_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_body", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("replay_of_id", sa.Integer(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('pending', 'succeeded', 'dead_letter')",
            name="status",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"], ["webhook_subscription.id"], ondelete="CASCADE"
        ),
        # CASCADE so deleting an original delivery cannot SET NULL its
        # replays into a dedupe-index collision (see the model comment).
        sa.ForeignKeyConstraint(["replay_of_id"], ["webhook_delivery.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_webhook_delivery_subscription_id_id",
        "webhook_delivery",
        ["subscription_id", "id"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_delivery_due",
        "webhook_delivery",
        ["status", "next_attempt_at"],
        unique=False,
    )
    # The retention age sweep filters finished rows by created_at.
    op.create_index(
        "ix_webhook_delivery_finished_created_at",
        "webhook_delivery",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status <> 'pending'"),
    )
    # Dedupe backstop: one outbox row per activity/subscription; replays and
    # NULL-activity test deliveries are outside the predicate.
    op.create_index(
        "uq_webhook_delivery_subscription_activity",
        "webhook_delivery",
        ["subscription_id", "activity_id"],
        unique=True,
        postgresql_where=sa.text("activity_id IS NOT NULL AND replay_of_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_webhook_delivery_finished_created_at", table_name="webhook_delivery"
    )
    op.drop_index(
        "uq_webhook_delivery_subscription_activity", table_name="webhook_delivery"
    )
    op.drop_index("ix_webhook_delivery_due", table_name="webhook_delivery")
    op.drop_index("ix_webhook_delivery_subscription_id_id", table_name="webhook_delivery")
    op.drop_table("webhook_delivery")
    op.drop_index("ix_webhook_subscription_project_id", table_name="webhook_subscription")
    op.drop_table("webhook_subscription")

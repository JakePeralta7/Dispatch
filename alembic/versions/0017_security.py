"""Security hardening: MFA, session management and the security audit log.

Additive migration on the 0016 head (provisional 0017; the orchestrator
renumbers it on rebase).

* ``session`` gains ``mfa_verified_at`` (NULL while a login is waiting for
  its second factor), ``mfa_setup_required`` (the post-grace restricted
  state), and ``ip_address``/``user_agent`` for the session list.
* ``user_mfa`` -- one row per user: the Fernet-encrypted TOTP secret
  (never plaintext), the enable stamp, the last accepted time step
  (replay protection) and the grace window start.
* ``mfa_recovery_code`` -- only keyed SHA-256 (HMAC) hashes of
  single-use recovery codes, with a used stamp.
* ``security_event`` -- the dedicated append-only security audit log,
  separate from the business ``activity_event`` stream: auth outcomes,
  MFA, password reset/change, session and token lifecycle, admin and
  settings changes. ``detail`` is a redacted JSONB document.

Downgrade drops the new tables and columns in reverse order.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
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
    op.add_column(
        "session",
        sa.Column("mfa_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "session",
        sa.Column(
            "mfa_setup_required",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column("session", sa.Column("ip_address", sa.String(length=45), nullable=True))
    op.add_column("session", sa.Column("user_agent", sa.String(length=255), nullable=True))
    # Existing sessions predate MFA: stamp them verified so an upgrade never
    # locks signed-in users behind a challenge they cannot satisfy.
    op.execute(
        sa.text(
            "UPDATE session SET mfa_verified_at = COALESCE(last_seen_at, now()) "
            "WHERE mfa_verified_at IS NULL"
        )
    )

    op.create_table(
        "user_mfa",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("secret_ciphertext", sa.Text(), nullable=True),
        sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_step", sa.BigInteger(), nullable=True),
        sa.Column("grace_started_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )

    op.create_table(
        "mfa_recovery_code",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "code_hash", name="uq_mfa_recovery_code_user_hash"),
    )
    op.create_index(
        "ix_mfa_recovery_code_user_id", "mfa_recovery_code", ["user_id"], unique=False
    )

    op.create_table(
        "security_event",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("detail", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "outcome IN ('success', 'failure', 'denied', 'info')", name="outcome"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["actor_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_security_event_created_at", "security_event", ["created_at"])
    op.create_index(
        "ix_security_event_type_created", "security_event", ["event_type", "created_at"]
    )
    op.create_index("ix_security_event_user_created", "security_event", ["user_id", "created_at"])
    op.create_index(
        "ix_security_event_actor_created", "security_event", ["actor_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_security_event_actor_created", table_name="security_event")
    op.drop_index("ix_security_event_user_created", table_name="security_event")
    op.drop_index("ix_security_event_type_created", table_name="security_event")
    op.drop_index("ix_security_event_created_at", table_name="security_event")
    op.drop_table("security_event")
    op.drop_index("ix_mfa_recovery_code_user_id", table_name="mfa_recovery_code")
    op.drop_table("mfa_recovery_code")
    op.drop_table("user_mfa")
    op.drop_column("session", "user_agent")
    op.drop_column("session", "ip_address")
    op.drop_column("session", "mfa_setup_required")
    op.drop_column("session", "mfa_verified_at")
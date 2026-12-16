"""UI-owned runtime settings document and encrypted secrets table (expand).

Additive migration: creates the `app_settings` singleton document (global
monotonic revision, JSONB non-secret values, timestamps, nullable actor FK,
and a one-time legacy env import marker) and `app_setting_secret` holding
only Fernet ciphertext keyed by the runtime setting key. Seeds the
singleton row at revision 0 with no values.

Downgrade drops both new tables (nothing pre-existing is altered).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-16 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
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
        "app_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "values",
            JSONB,
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("legacy_env_imported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by_user_id", sa.Integer(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("id = 1", name="id_singleton"),
    )
    op.create_index(
        "ix_app_settings_updated_by_user_id",
        "app_settings",
        ["updated_by_user_id"],
        unique=False,
    )
    # Seed the singleton document so optimistic updates always target a row;
    # the service also inserts-on-conflict for truncated test databases.
    op.execute(
        "INSERT INTO app_settings (id, revision, values) "
        "VALUES (1, 0, '{}'::jsonb) ON CONFLICT (id) DO NOTHING"
    )

    op.create_table(
        "app_setting_secret",
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("ciphertext", sa.Text(), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("key"),
        sa.CheckConstraint("length(ciphertext) > 0", name="ciphertext_nonempty"),
    )


def downgrade() -> None:
    op.drop_table("app_setting_secret")
    op.drop_index("ix_app_settings_updated_by_user_id", table_name="app_settings")
    op.drop_table("app_settings")

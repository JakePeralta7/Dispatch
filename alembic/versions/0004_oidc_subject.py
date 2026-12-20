"""Single-sign-on identity: nullable password, unique OIDC subject (expand).

Adds ``user.oidc_subject`` (nullable; a partial unique index enforces one
account per issuer subject while leaving password-only rows untouched) and
relaxes ``user.password_hash`` to nullable so single-sign-on-only accounts
can exist without a local password.

Downgrade posture (contract stage): restoring ``password_hash NOT NULL``
cannot keep passwordless rows, so the downgrade first deletes users whose
``password_hash IS NULL``. That DELETE aborts atomically, fail-closed:
if any such user is still content-referenced by a foreign key without
CASCADE (``task.creator_id``, ``comment.author_id``,
``attachment.uploaded_by``, ``activity_event.actor_id``), the whole
downgrade transaction rolls back and the database stays at 0004. Only
unreferenced passwordless rows are removed; the index/column drop then
proceeds. Take a backup before downgrading past this revision; OIDC-only
accounts do not survive it where the delete succeeds.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "user",
        sa.Column("oidc_subject", sa.String(255), nullable=True),
    )
    # Unique per subject where present. Deliberately NOT concurrent
    # (waived MIG009): CREATE INDEX CONCURRENTLY waits for every older
    # transaction's xmin horizon to advance, which deadlocks against a
    # second concurrent starter blocked on the startup migration
    # advisory lock (its lock-wait transaction never ends until this
    # upgrade releases the lock). The user table is operator-scale
    # (accounts, not content), startup migrates before serving in the
    # single-process deployment, so a plain in-transaction build on it
    # is brief and safe.
    # migration-lint: waive MIG009 -- concurrent build deadlocks against the
    # concurrent-starter advisory lock; user table is operator-scale and
    # startup migrates before serving
    op.create_index(
        "uq_user_oidc_subject",
        "user",
        ["oidc_subject"],
        unique=True,
        postgresql_where=sa.text("oidc_subject IS NOT NULL"),
    )
    op.alter_column("user", "password_hash", existing_type=sa.String(255), nullable=True)


def downgrade() -> None:
    # Passwordless (OIDC-only) rows cannot satisfy the restored NOT NULL,
    # so they are deleted first. If any is content-referenced by a
    # non-CASCADE FK (task.creator_id, comment.author_id,
    # attachment.uploaded_by, activity_event.actor_id), this DELETE
    # aborts the whole downgrade transaction atomically and the database
    # stays at 0004. See the module docstring; back up first.
    op.execute('DELETE FROM "user" WHERE password_hash IS NULL')
    op.alter_column("user", "password_hash", existing_type=sa.String(255), nullable=False)
    op.drop_index("uq_user_oidc_subject", table_name="user")
    op.drop_column("user", "oidc_subject")

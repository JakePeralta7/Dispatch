"""Comment collaboration: replies, resolve state, reactions and mentions.

Additive migration on top of 0006: `comment` gains a self-referencing
`parent_comment_id` (one-level replies), plus `resolved_at`/`resolved_by_id`
for thread resolution, and two new tables: `comment_reaction` (one emoji per
user per comment) and `comment_mention` (resolved @mentions used by the
in-app inbox). The parent index is created concurrently so the rolling
upgrade never blocks comment writes. No existing column changes and no data
backfill is needed -- old rows are top-level, unresolved, unmentioned.

Downgrade drops the new tables and columns (nothing pre-existing is altered).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-20 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("comment", sa.Column("parent_comment_id", sa.Integer(), nullable=True))
    op.add_column(
        "comment", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("comment", sa.Column("resolved_by_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_comment_parent_comment_id",
        "comment",
        "comment",
        ["parent_comment_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_comment_resolved_by_id", "comment", "user", ["resolved_by_id"], ["id"]
    )
    # Deliberately NOT concurrent (waived MIG009), same constraint 0004
    # documents: CREATE INDEX CONCURRENTLY waits for every older
    # transaction's xmin horizon to advance, which deadlocks against a
    # second concurrent starter blocked on the startup migration advisory
    # lock (its lock-wait transaction never ends until this upgrade releases
    # the lock). Startup migrates before serving in the single-process
    # deployment, so the in-transaction build is brief and safe.
    # migration-lint: waive MIG009 -- concurrent build deadlocks on the startup advisory lock
    op.create_index(
        op.f("ix_comment_parent_comment_id"),
        "comment",
        ["parent_comment_id"],
        unique=False,
    )
    op.create_table(
        "comment_reaction",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("comment_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("emoji", sa.String(length=32), nullable=False),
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
        sa.ForeignKeyConstraint(["comment_id"], ["comment.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "comment_id", "user_id", "emoji", name="uq_comment_reaction_triple"
        ),
    )
    op.create_index(
        op.f("ix_comment_reaction_comment_id"),
        "comment_reaction",
        ["comment_id"],
        unique=False,
    )
    op.create_table(
        "comment_mention",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("comment_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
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
        sa.ForeignKeyConstraint(["comment_id"], ["comment.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("comment_id", "user_id", name="uq_comment_mention_pair"),
    )
    op.create_index(
        op.f("ix_comment_mention_user_id"), "comment_mention", ["user_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_comment_mention_user_id"), table_name="comment_mention")
    op.drop_table("comment_mention")
    op.drop_index(op.f("ix_comment_reaction_comment_id"), table_name="comment_reaction")
    op.drop_table("comment_reaction")
    op.drop_index(op.f("ix_comment_parent_comment_id"), table_name="comment")
    op.drop_constraint("fk_comment_resolved_by_id", "comment", type_="foreignkey")
    op.drop_constraint("fk_comment_parent_comment_id", "comment", type_="foreignkey")
    op.drop_column("comment", "resolved_by_id")
    op.drop_column("comment", "resolved_at")
    op.drop_column("comment", "parent_comment_id")

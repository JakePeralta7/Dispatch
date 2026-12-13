"""Full-text search vectors and saved filters.

Adds ``saved_filter`` (per-user stored filter criteria) and FTS support:
a nullable ``tsvector`` column on ``task`` (title weight A +
description_text weight B) and on ``comment`` (body_text weight A), each
with a GIN index and a BEFORE INSERT/UPDATE trigger that maintains the
vector from the source columns. The ORM maps the columns read-only; the
triggers are the only writers, so inserts through any path (API, CLI,
direct rows) are searchable immediately. Existing rows are backfilled
with the same expression the triggers use.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-13 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TSVECTOR = postgresql.TSVECTOR

_TASK_VECTOR = (
    "setweight(to_tsvector('english', coalesce(NEW.title, '')), 'A')"
    " || setweight(to_tsvector('english', coalesce(NEW.description_text, '')), 'B')"
)
_COMMENT_VECTOR = "setweight(to_tsvector('english', coalesce(NEW.body_text, '')), 'A')"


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
        "saved_filter",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column(
            "criteria",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        *_timestamps(),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_saved_filter_user_id", "saved_filter", ["user_id"], unique=False)

    op.add_column("task", sa.Column("search_vector", TSVECTOR, nullable=True))
    op.add_column("comment", sa.Column("search_vector", TSVECTOR, nullable=True))
    op.create_index(
        "ix_task_search_vector", "task", ["search_vector"], unique=False, postgresql_using="gin"
    )
    op.create_index(
        "ix_comment_search_vector",
        "comment",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION dispatch_task_search_vector() RETURNS trigger AS $$
        BEGIN
            NEW.search_vector :=
                setweight(to_tsvector('english', coalesce(NEW.title, '')), 'A')
                || setweight(to_tsvector('english', coalesce(NEW.description_text, '')), 'B');
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION dispatch_comment_search_vector() RETURNS trigger AS $$
        BEGIN
            NEW.search_vector :=
                setweight(to_tsvector('english', coalesce(NEW.body_text, '')), 'A');
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_task_search_vector
        BEFORE INSERT OR UPDATE ON task
        FOR EACH ROW EXECUTE FUNCTION dispatch_task_search_vector();
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_comment_search_vector
        BEFORE INSERT OR UPDATE ON comment
        FOR EACH ROW EXECUTE FUNCTION dispatch_comment_search_vector();
        """
    )
    # Backfill rows that predate the triggers with the same expressions.
    op.execute(
        """
        UPDATE task SET search_vector =
            setweight(to_tsvector('english', coalesce(title, '')), 'A')
            || setweight(to_tsvector('english', coalesce(description_text, '')), 'B');
        """
    )
    op.execute(
        """
        UPDATE comment SET search_vector =
            setweight(to_tsvector('english', coalesce(body_text, '')), 'A');
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_comment_search_vector ON comment")
    op.execute("DROP TRIGGER IF EXISTS trg_task_search_vector ON task")
    op.execute("DROP FUNCTION IF EXISTS dispatch_comment_search_vector()")
    op.execute("DROP FUNCTION IF EXISTS dispatch_task_search_vector()")
    op.drop_index("ix_comment_search_vector", table_name="comment")
    op.drop_index("ix_task_search_vector", table_name="task")
    op.drop_column("comment", "search_vector")
    op.drop_column("task", "search_vector")
    op.drop_index("ix_saved_filter_user_id", table_name="saved_filter")
    op.drop_table("saved_filter")

"""Setup completion marker, singleton check, and nullable system activity.

Adds setup_state.completed_at (the moment first-admin setup finished,
written atomically by bootstrap/CLI) and a CHECK (id = 1) so the setup
singleton is enforced by the database, not only by the id=1 convention.
Also makes activity_event.workspace_id nullable so system events with
no workspace (the CLI's setup.admin_created on a fresh instance) can be
recorded; business events always carry a workspace.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-13 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "setup_state",
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Suffix only: the metadata naming convention expands it to
    # ck_setup_state_id_singleton on both the model and migration sides.
    op.create_check_constraint("id_singleton", "setup_state", "id = 1")
    op.alter_column("activity_event", "workspace_id", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    # System rows recorded while workspace_id was nullable cannot survive
    # restoring NOT NULL; they are bootstrap audit rows, dropped here.
    op.execute("DELETE FROM activity_event WHERE workspace_id IS NULL")
    op.alter_column("activity_event", "workspace_id", existing_type=sa.Integer(), nullable=False)
    op.drop_constraint("id_singleton", "setup_state", type_="check")
    op.drop_column("setup_state", "completed_at")

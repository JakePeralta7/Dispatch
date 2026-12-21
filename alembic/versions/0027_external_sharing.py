"""External sharing (E19): public share links and the guest membership roles.

Additive migration on the 0026 head (renumbered from the provisional 0025
after rebasing onto EAB-101 time tracking 0025 and EAB-100 workload 0026):

* ``share_link`` -- one hashed-token, read-only capability per target
  (project, board or task), with optional password hash, expiry and
  revocation. The plaintext token is never stored.
* ``workspace_member.role`` widens with ``guest`` (a workspace member scoped
  to explicitly granted projects).
* ``project_member.role`` widens with ``commenter`` (read plus comment); it
  also keeps the four ranked roles.

Downgrade drops ``share_link`` and restores the pre-E19 role domains: guest
workspace memberships and their project grants are removed (never silently
promoted to viewer, which would grant workspace-wide access) and commenter
project rows become viewer (read-only).

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-21 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_WORKSPACE_ROLES = "role IN ('owner', 'admin', 'member', 'viewer')"
_NEW_WORKSPACE_ROLES = "role IN ('owner', 'admin', 'member', 'viewer', 'guest')"
_OLD_PROJECT_ROLES = "role IN ('owner', 'admin', 'member', 'viewer')"
_NEW_PROJECT_ROLES = "role IN ('owner', 'admin', 'member', 'commenter', 'viewer')"


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "share_link",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("board_id", sa.Integer(), nullable=True),
        sa.Column("task_id", sa.Integer(), nullable=True),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("label", sa.String(length=150), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("token_prefix", sa.String(length=16), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("access_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        *_timestamps(),
        sa.CheckConstraint("scope IN ('project', 'board', 'task')", name="scope"),
        sa.CheckConstraint(
            "(scope = 'project' AND board_id IS NULL AND task_id IS NULL) OR "
            "(scope = 'board' AND board_id IS NOT NULL AND task_id IS NULL) OR "
            "(scope = 'task' AND task_id IS NOT NULL AND board_id IS NULL)",
            name="target_matches_scope",
        ),
        sa.CheckConstraint("access_count >= 0", name="access_count_non_negative"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["board_id"], ["board.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by_id"], ["user.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_share_link_token_hash"),
    )
    op.create_index("ix_share_link_project_id", "share_link", ["project_id"], unique=False)
    op.create_index("ix_share_link_expires_at", "share_link", ["expires_at"], unique=False)

    # migration-lint: waive MIG003 -- immediately replaced by a strictly wider check
    op.drop_constraint("role", "workspace_member", type_="check")
    op.create_check_constraint("role", "workspace_member", _NEW_WORKSPACE_ROLES)
    # migration-lint: waive MIG003 -- immediately replaced by a strictly wider check
    op.drop_constraint("role", "project_member", type_="check")
    op.create_check_constraint("role", "project_member", _NEW_PROJECT_ROLES)


def downgrade() -> None:
    op.drop_constraint("role", "project_member", type_="check")
    op.execute("UPDATE project_member SET role = 'viewer' WHERE role = 'commenter'")
    op.create_check_constraint("role", "project_member", _OLD_PROJECT_ROLES)

    op.drop_constraint("role", "workspace_member", type_="check")
    # Guest access is represented by project_member grants that would survive a
    # workspace-membership delete, so remove those first, then the guests.
    op.execute(
        "DELETE FROM project_member pm USING workspace_member wm, project p "
        "WHERE wm.user_id = pm.user_id AND wm.role = 'guest' "
        "AND p.id = pm.project_id AND p.workspace_id = wm.workspace_id"
    )
    op.execute("DELETE FROM workspace_member WHERE role = 'guest'")
    op.create_check_constraint("role", "workspace_member", _OLD_WORKSPACE_ROLES)

    op.drop_index("ix_share_link_expires_at", table_name="share_link")
    op.drop_index("ix_share_link_project_id", table_name="share_link")
    op.drop_table("share_link")

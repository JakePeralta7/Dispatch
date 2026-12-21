"""Saved views: allow the timeline/Gantt layout.

EAB-95 adds a fourth presentation to saved views. The ``saved_filter.layout``
check constraint from 0015 only admits list/board/calendar, so this revision
replaces it with the wider list/board/calendar/timeline constraint. No data
changes: existing rows keep their layout, and old code keeps working during a
rolling deploy because every value it writes is still valid in the new
constraint (the drop and recreate happen in one transaction).

Downgrade first demotes any timeline rows to ``list`` (the old constraint
would reject them) and then restores the 0015 constraint.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-21 00:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LAYOUTS = "('list', 'board', 'calendar', 'timeline')"
_LEGACY_LAYOUTS = "('list', 'board', 'calendar')"


def upgrade() -> None:
    # migration-lint: waive MIG003 -- immediately replaced by a strictly wider check; old code's values stay valid
    op.drop_constraint("layout", "saved_filter", type_="check")
    op.create_check_constraint("layout", "saved_filter", f"layout IN {_LAYOUTS}")


def downgrade() -> None:
    op.execute("UPDATE saved_filter SET layout = 'list' WHERE layout = 'timeline'")
    op.drop_constraint("layout", "saved_filter", type_="check")
    op.create_check_constraint("layout", "saved_filter", f"layout IN {_LEGACY_LAYOUTS}")

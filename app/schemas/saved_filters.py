"""Saved-view models.

A saved view is the old saved filter plus presentation state: layout,
sort, grouping, visible columns and sharing. Criteria keep their
existing validated shape (see app/services/saved_filters.py) and the
legacy ``/saved-filters`` endpoints stay the canonical surface.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.models import SavedFilter
from app.schemas.common import Name100
from app.vocabularies import SavedViewLayout, SavedViewSharing

# Criteria shape (validated server-side in app/services/saved_filters.py):
# {status_ids[], status_category, assignee_id|"me", project_ids[], tag_ids[],
#  due, q, priority[], due_before, due_after, start_before, start_after,
#  created_by|"me", watcher|"me", completed, is_milestone, approval_state[],
#  approver_id|"me", custom_field_id[],
#  custom_field_value[], custom_field_empty[], custom_sort}. Saved views are
#  stored queries: clients replay criteria against the existing list
#  endpoints; there is no execution endpoint.


class SavedFilterCreate(BaseModel):
    name: Name100
    project_id: int | None = None
    criteria: dict[str, object]
    layout: SavedViewLayout = "list"
    #: ``<field>:<asc|desc>`` or the custom-field form ``field:<id>:<asc|desc>``.
    sort: str | None = None
    #: ``status``, ``assignee``, ``priority``, ``due_date`` or ``field:<id>``.
    group_by: str | None = None
    #: List columns to show; omitted/empty means the default column set.
    visible_columns: list[str] | None = None
    sharing: SavedViewSharing = "private"


class SavedFilterPatch(BaseModel):
    name: Name100 | None = None
    project_id: int | None = None
    criteria: dict[str, object] | None = None
    layout: SavedViewLayout | None = None
    sort: str | None = None
    group_by: str | None = None
    visible_columns: list[str] | None = None
    sharing: SavedViewSharing | None = None
    #: When supplied, the stored version must match or the patch is a 409.
    version: int | None = Field(default=None, ge=1)


class SavedFilterRead(BaseModel):
    id: int
    name: str
    project_id: int | None
    criteria: dict[str, object]
    layout: SavedViewLayout
    sort: str | None
    group_by: str | None
    visible_columns: list[str]
    sharing: SavedViewSharing
    owner_id: int
    owner_display_name: str | None
    #: The caller's default for this view's project (never stored on the row).
    is_default: bool
    version: int
    created_at: datetime
    updated_at: datetime


def saved_filter_read(
    row: SavedFilter,
    *,
    owner_display_name: str | None = None,
    is_default: bool = False,
) -> SavedFilterRead:
    return SavedFilterRead(
        id=row.id,
        name=row.name,
        project_id=row.project_id,
        criteria=dict(row.criteria),
        layout=row.layout,  # type: ignore[arg-type]  # CHECK-constrained
        sort=row.sort,
        group_by=row.group_by,
        visible_columns=list(row.visible_columns or []),
        sharing=row.sharing,  # type: ignore[arg-type]  # CHECK-constrained
        owner_id=row.user_id,
        owner_display_name=owner_display_name,
        is_default=is_default,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )

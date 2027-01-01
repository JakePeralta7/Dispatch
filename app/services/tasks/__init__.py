"""Task engine service: keys, CRUD, fractional moves, subtasks, tags,
watchers, relations and the activity log.

This module owns the SQL, authorization gates and activity recording
that used to live inline in the tasks router; the router now only
translates HTTP requests/responses. Every function here takes an
AsyncSession and the acting User explicitly, so the logic is callable
from tests and future non-HTTP callers without HTTP fixtures.

Visibility is project-scoped on every path: invisible task/project
ids are 404, visible-but-insufficient writes are 403, and viewers are
read-only (except watching/unwatching themselves).

Soft-delete rule (pinned): deleting a parent does not cascade. Subtask
rows keep deleted_at IS NULL but become unreachable while the parent is
deleted -- detail 404s via the parent, list/columns exclude orphans of
deleted parents, and restoring a subtask is 409 while its parent is deleted.
Restoring the parent makes its subtasks reachable again.

Ordering keys are scoped per (project, status): appends, moves and patches
compute one fresh key between the live neighbours in that scope. Every
position-computing path first takes pg_advisory_xact_lock per touched
(project, status) column (ascending status_id when two columns change), so
concurrent writers in one column serialise and can never compute the same
candidate key from snapshots that exclude each other's uncommitted rows.
Neighbours and pool rows are re-read fresh after the locks. Task
numbers come from project_task_sequence under a row lock, so numbers are
sequential per project and never reused, even after deletes.

Activity rows are written in the caller's transaction; the bus publish
happens strictly after commit (see publish_activity_row).

The implementation is split by section (core, positions, reads, mutations,
taxonomy, activity, idempotency); this package re-exports the public surface
so existing import paths stay unchanged.
"""

from __future__ import annotations

from app.services.tasks.activity import (
    list_project_activity,
    list_task_activity,
    publish_activity_row,
)
from app.services.tasks.assignees import (
    add_task_assignee,
    remove_task_assignee,
    set_primary_assignee,
)
from app.services.tasks.bulk import bulk_tasks
from app.services.tasks.core import not_orphan_condition, resolve_task
from app.services.tasks.idempotency import create_task_idempotent
from app.services.tasks.materialize import materialize_next_occurrence
from app.services.tasks.mutations import (
    create_task,
    create_task_in_transaction,
    delete_task,
    duplicate_task,
    move_task,
    restore_task,
    update_task,
)
from app.services.tasks.reads import (
    get_board_columns,
    get_task,
    get_task_by_key,
    list_my_tasks,
    list_tasks,
    resolved_relation,
)
from app.services.tasks.taxonomy import (
    add_watcher,
    attach_tag,
    create_relation,
    create_tag,
    delete_relation,
    detach_tag,
    list_tags,
    remove_watcher,
)

__all__ = [
    "add_task_assignee",
    "add_watcher",
    "attach_tag",
    "bulk_tasks",
    "create_relation",
    "create_tag",
    "create_task",
    "create_task_idempotent",
    "create_task_in_transaction",
    "delete_relation",
    "delete_task",
    "detach_tag",
    "duplicate_task",
    "get_board_columns",
    "get_task",
    "get_task_by_key",
    "list_my_tasks",
    "list_project_activity",
    "list_tags",
    "list_task_activity",
    "list_tasks",
    "materialize_next_occurrence",
    "move_task",
    "not_orphan_condition",
    "publish_activity_row",
    "remove_task_assignee",
    "remove_watcher",
    "resolve_task",
    "resolved_relation",
    "restore_task",
    "set_primary_assignee",
    "update_task",
]

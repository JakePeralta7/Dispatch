"""Task-list query building: filters and deterministic server-side sort.

Extracted from :mod:`app.services.tasks.reads` (which must stay within its
BE-06 module-surface budget) and also home to the shared id-or-``me``
parameter parsers used by the search endpoint. Everything here is pure SQL
expression construction - no database access and no authorization; callers
scope visibility before applying these predicates.

Sort semantics:

- ``status`` orders by the status column position.
- ``position`` orders by status position first, then the per-column
  fractional position key: keys are generated per (project, status), so
  comparing them across columns would interleave columns by coincidence.
- ``priority`` uses severity order (none < low < medium < high < urgent),
  not the alphabetical enum text.
- ``assignee`` orders by the primary assignee's display name (nulls last),
  not by the numeric user id.
- ``due_date``/``start_date`` put unset dates last in both directions.
- Every sort appends the task id in the requested direction as a stable
  tiebreak, so equal keys can never reorder between requests or pages.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import String, case, exists, func, or_, select
from sqlalchemy.orm import aliased

from app.errors import validation_error
from app.models import (
    Project,
    Task,
    TaskApproval,
    TaskApprovalApprover,
    TaskAssignee,
    TaskStatus,
    TaskTag,
    TaskWatcher,
    User,
)
from app.vocabularies import APPROVAL_STATES, DUE_FILTERS, TASK_CATEGORIES, TASK_GROUP_FIELDS

#: Severity order for sorting by priority (the CHECK constraint is the domain).
_PRIORITY_RANK: dict[str, int] = {"none": 0, "low": 1, "medium": 2, "high": 3, "urgent": 4}

#: Sortable task-list fields.
_SORT_FIELDS = frozenset(
    {
        "status",
        "position",
        "priority",
        "due_date",
        "start_date",
        "created_at",
        "updated_at",
        "title",
        "key",
        "assignee",
    }
)
_NULLABLE_SORT_FIELDS = frozenset({"due_date", "start_date", "assignee"})


def parse_int_filter(value: str, field: str) -> int:
    """Parse an integer id query value (422 with the field on malformed input)."""
    try:
        return int(value)
    except ValueError:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            field,
            "Input should be an integer id.",
        ) from None


def parse_user_filter(value: str, field: str, me_id: int) -> int:
    """Resolve an id-or-``me`` filter value to a user id (422 when malformed)."""
    if value == "me":
        return me_id
    return parse_int_filter(value, field)


def _parse_sort(sort: str) -> tuple[str, str]:
    """Split ``field:direction`` (direction defaults to asc) and validate both."""
    field, _, direction = sort.partition(":")
    field = field.strip()
    direction = direction.strip().lower() or "asc"
    if field not in _SORT_FIELDS or direction not in ("asc", "desc"):
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "sort",
            "Use field:asc or field:desc with one of " + ", ".join(sorted(_SORT_FIELDS)) + ".",
        )
    return field, direction


def normalize_sort(sort: str) -> str:
    """Validate ``field:direction`` and return the canonical form."""
    field, direction = _parse_sort(sort)
    return f"{field}:{direction}"


def _ordering_expressions(field: str) -> list[Any]:
    """The sort key expressions for *field*, most significant first."""
    if field == "status":
        return [TaskStatus.position_key]
    if field == "position":
        return [TaskStatus.position_key, Task.position_key]
    if field == "priority":
        return [
            case(
                *[(Task.priority == name, rank) for name, rank in _PRIORITY_RANK.items() if rank],
                else_=0,
            )
        ]
    if field == "due_date":
        return [Task.due_date]
    if field == "start_date":
        return [Task.start_date]
    if field == "created_at":
        return [Task.created_at]
    if field == "updated_at":
        return [Task.updated_at]
    if field == "title":
        return [Task.title]
    if field == "key":
        return [Task.task_number]
    if field == "assignee":
        return [User.display_name, User.username]
    raise AssertionError(f"unhandled sort field: {field}")


def apply_task_sort(stmt: Any, sort: str | None) -> Any:
    """Apply the default order or a validated ``field:direction`` sort."""
    if sort is None:
        return stmt.order_by(TaskStatus.position_key, Task.position_key, Task.id)
    field, direction = _parse_sort(sort)
    if field == "assignee":
        # Display-name ordering needs the user row; the read model's own
        # assignee lookup stays a separate batched query.
        stmt = stmt.outerjoin(User, User.id == Task.assignee_id)
    for expression in _ordering_expressions(field):
        ordered = expression.desc() if direction == "desc" else expression.asc()
        if field in _NULLABLE_SORT_FIELDS:
            ordered = ordered.nulls_last()
        stmt = stmt.order_by(ordered)
    return stmt.order_by(Task.id.desc() if direction == "desc" else Task.id.asc())


def apply_task_grouping(stmt: Any, group_by: str | None) -> Any:
    """Prepend the grouping order for a built-in group key.

    Grouping does not change the response shape: it orders rows so each
    group is contiguous before the requested sort applies, and the client
    partitions the page. A ``field:<id>`` group is applied by the caller
    (it needs the field definition to know the projection column).
    """
    if group_by is None:
        return stmt
    if group_by == "status":
        return stmt.order_by(TaskStatus.position_key.asc(), TaskStatus.id.asc())
    if group_by == "assignee":
        group_user = aliased(User)
        return stmt.outerjoin(group_user, group_user.id == Task.assignee_id).order_by(
            group_user.display_name.asc().nulls_last(), group_user.username.asc().nulls_last()
        )
    if group_by == "priority":
        return stmt.order_by(
            case(
                *[(Task.priority == name, rank) for name, rank in _PRIORITY_RANK.items() if rank],
                else_=0,
            ).asc()
        )
    if group_by == "due_date":
        return stmt.order_by(Task.due_date.asc().nulls_last())
    raise validation_error(
        "validation_error",
        "Request validation failed.",
        "group_by",
        "Use one of " + ", ".join(TASK_GROUP_FIELDS) + " or field:<id>.",
    )


def apply_due_filter(stmt: Any, due: str | None) -> Any:
    """Apply the shared due-date filter (overdue/today/week/none)."""
    if due is None:
        return stmt
    if due not in DUE_FILTERS:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "due",
            "Use one of " + ", ".join(DUE_FILTERS) + ".",
        )
    today = datetime.now(UTC).date()
    if due == "overdue":
        return stmt.where(Task.due_date < today)
    if due == "today":
        return stmt.where(Task.due_date == today)
    if due == "week":
        return stmt.where(Task.due_date >= today, Task.due_date <= today + timedelta(days=7))
    return stmt.where(Task.due_date.is_(None))


def apply_task_list_filters(
    stmt: Any,
    *,
    project: Project,
    user_id: int,
    status_id: list[int] | None = None,
    status_category: str | None = None,
    assignee_id: str | None = None,
    parent_task_id: str | None = None,
    due: str | None = None,
    tag_id: list[int] | None = None,
    q: str | None = None,
    priority: list[str] | None = None,
    due_before: date | None = None,
    due_after: date | None = None,
    start_before: date | None = None,
    start_after: date | None = None,
    created_by: str | None = None,
    watcher: str | None = None,
    completed: bool | None = None,
    is_milestone: bool | None = None,
    approval_state: list[str] | None = None,
    approver_id: str | None = None,
) -> Any:
    """AND every requested list filter onto *stmt* (already project-scoped)."""
    if status_id:
        stmt = stmt.where(Task.status_id.in_(status_id))
    if status_category is not None:
        if status_category not in TASK_CATEGORIES:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "status_category",
                "Use one of todo, in_progress, done.",
            )
        stmt = stmt.where(TaskStatus.category == status_category)
    if tag_id:
        tagged = select(TaskTag.task_id).where(TaskTag.tag_id.in_(tag_id))
        stmt = stmt.where(Task.id.in_(tagged))
    if assignee_id is not None:
        # Any assignee matches: the primary FK or a co-assignee row. This is
        # what makes "assigned to me" and My Tasks include collaborators.
        wanted = parse_user_filter(assignee_id, "assignee_id", user_id)
        co_assignee = exists(
            select(1).where(TaskAssignee.task_id == Task.id, TaskAssignee.user_id == wanted)
        )
        stmt = stmt.where(or_(Task.assignee_id == wanted, co_assignee))
    if parent_task_id is not None:
        if parent_task_id == "none":
            stmt = stmt.where(Task.parent_task_id.is_(None))
        else:
            stmt = stmt.where(
                Task.parent_task_id == parse_int_filter(parent_task_id, "parent_task_id")
            )
    stmt = apply_due_filter(stmt, due)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        key_expr = func.concat(project.key_prefix, "-", func.cast(Task.task_number, String))
        stmt = stmt.where(
            or_(Task.title.ilike(pattern, escape="\\"), key_expr.ilike(pattern, escape="\\"))
        )
    if priority:
        for value in priority:
            if value not in _PRIORITY_RANK:
                raise validation_error(
                    "validation_error",
                    "Request validation failed.",
                    "priority",
                    "Use one of none, low, medium, high, urgent.",
                )
        stmt = stmt.where(Task.priority.in_(priority))
    if due_before is not None:
        stmt = stmt.where(Task.due_date <= due_before)
    if due_after is not None:
        stmt = stmt.where(Task.due_date >= due_after)
    if start_before is not None:
        stmt = stmt.where(Task.start_date <= start_before)
    if start_after is not None:
        stmt = stmt.where(Task.start_date >= start_after)
    if created_by is not None:
        stmt = stmt.where(Task.creator_id == parse_user_filter(created_by, "created_by", user_id))
    if watcher is not None:
        watched = select(TaskWatcher.task_id).where(
            TaskWatcher.user_id == parse_user_filter(watcher, "watcher", user_id)
        )
        stmt = stmt.where(Task.id.in_(watched))
    if completed is not None:
        stmt = stmt.where(
            Task.completed_at.is_not(None) if completed else Task.completed_at.is_(None)
        )
    if is_milestone is not None:
        stmt = stmt.where(Task.is_milestone.is_(is_milestone))
    if approval_state:
        # Any-of over the requested states; not_required is the absence of an
        # approval row, every other value is that row's state.
        conditions = []
        for value in approval_state:
            if value not in APPROVAL_STATES:
                raise validation_error(
                    "validation_error",
                    "Request validation failed.",
                    "approval_state",
                    "Use one of " + ", ".join(APPROVAL_STATES) + ".",
                )
            if value == "not_required":
                conditions.append(~exists(select(1).where(TaskApproval.task_id == Task.id)))
            else:
                conditions.append(
                    exists(
                        select(1).where(
                            TaskApproval.task_id == Task.id,
                            TaskApproval.state == value,
                        )
                    )
                )
        stmt = stmt.where(or_(*conditions))
    if approver_id is not None:
        wanted = parse_user_filter(approver_id, "approver_id", user_id)
        stmt = stmt.where(
            exists(
                select(1)
                .select_from(TaskApprovalApprover)
                .join(
                    TaskApproval,
                    TaskApproval.id == TaskApprovalApprover.approval_id,
                )
                .where(
                    TaskApproval.task_id == Task.id,
                    TaskApprovalApprover.user_id == wanted,
                )
            )
        )
    return stmt

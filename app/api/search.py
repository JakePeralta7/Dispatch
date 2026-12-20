"""Cross-project task search (Task 12).

Visibility is enforced in SQL: every candidate task must belong to a
project returned by :func:`app.services.authz.visible_project_id_select`, so
an invisible project's tasks can never contribute a hit. Matching covers
the rendered task key (exact, then prefix), the trigger-maintained
tsvector columns on task (title A + description_text B) and comment
(body A), and is deduped per task with a ``matched_in`` indicator.
User input goes through ``websearch_to_tsquery`` so quotes and operators
in ``q`` are data, never query syntax, and can never error the query;
the resulting tsquery is made prefix-augmented on its final lexeme.

Filters narrow the same visible set (project/status/assignee/type) and the
result is cursor-paginated over the deterministic
(relevance rank, ts_rank, task id) order: the opaque cursor carries the
last returned row's three sort values, so pages stay stable while new
tasks are created.
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Literal

from fastapi import APIRouter, Query
from sqlalchemy import String, and_, case, func, or_, select

from app.api.deps import Caller, DbSession
from app.errors import validation_error
from app.models import Comment, Project, Task, TaskStatus
from app.schemas.search import SearchItems, SearchResultRead
from app.schemas.statuses import status_summary
from app.services.authz import visible_project_id_select
from app.services.tasks import not_orphan_condition
from app.services.tasks.reads import parse_user_filter

router = APIRouter(tags=["search"])

_DEFAULT_LIMIT = 20
_MAX_LIMIT = 50
# Deterministic bound on user query text: NUL bytes are stripped (they are
# illegal in Postgres text binds and would 500 the query) and the result
# is truncated to this many characters.
_MAX_Q_LENGTH = 200
SearchType = Literal["task", "subtask"]


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _encode_cursor(rank: int, relevance: float, task_id: int) -> str:
    """Opaque, URL-safe cursor carrying one row's sort key."""
    payload = json.dumps({"r": rank, "s": relevance, "i": task_id}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode("ascii")).decode("ascii").rstrip("=")


def _decode_cursor(raw: str) -> tuple[int, float, int]:
    """Parse a cursor from :func:`_encode_cursor`; malformed input is a 422."""
    invalid = validation_error(
        "validation_error",
        "Request validation failed.",
        "cursor",
        "Use the next_cursor value returned by the previous search page.",
    )
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except ValueError, binascii.Error, UnicodeError:
        raise invalid from None
    if not isinstance(payload, dict):
        raise invalid
    rank, relevance, task_id = payload.get("r"), payload.get("s"), payload.get("i")
    if (
        type(rank) is not int
        or rank < 0
        or type(relevance) is not float
        or type(task_id) is not int
        or task_id <= 0
    ):
        raise invalid
    return rank, relevance, task_id


@router.get("/search", response_model=SearchItems)
async def search_tasks(
    db: DbSession,
    current: Caller,
    q: str = "",
    limit: int = Query(default=_DEFAULT_LIMIT, ge=1),
    cursor: str | None = None,
    project_id: list[int] | None = Query(default=None),
    status_id: list[int] | None = Query(default=None),
    assignee_id: str | None = None,
    type: SearchType | None = None,
) -> SearchItems:
    """Search visible tasks by key, title, description, or comment text.

    NUL bytes are stripped and the query truncated to 200 characters
    (deterministic, documented bound); blank-after-strip yields no hits.
    Filter by repeatable project/status ids, assignee (id or ``me``), and
    type (``task`` = top-level, ``subtask`` = has a parent), then pass
    ``next_cursor`` back as ``cursor`` for the following page.
    """
    query_text = q.replace("\x00", "").strip()[:_MAX_Q_LENGTH]
    if not query_text:
        return SearchItems(items=[])

    # websearch semantics: user quotes/operators are literal input. The
    # prefix augmentation appends ':*' to the final lexeme of the rendered
    # tsquery text; an empty websearch result (punctuation-only input)
    # stays empty and simply matches nothing.
    base_query = func.websearch_to_tsquery("english", query_text)
    base_text = func.cast(base_query, String)
    fts_query = case(
        (base_text == "", base_query),
        else_=func.to_tsquery("english", func.concat(base_text, ":*")),
    )

    rendered_key = func.concat(Project.key_prefix, "-", func.cast(Task.task_number, String))
    key_exact = func.lower(rendered_key) == query_text.lower()
    key_prefix_match = rendered_key.ilike(f"{_escape_like(query_text)}%", escape="\\")

    title_match = func.to_tsvector("english", Task.title).op("@@")(fts_query)
    description_match = func.to_tsvector("english", func.coalesce(Task.description_text, "")).op(
        "@@"
    )(fts_query)
    task_fts_match = Task.search_vector.op("@@")(fts_query)

    matched_in = case(
        (or_(key_exact, key_prefix_match), "key"),
        (title_match, "title"),
        (description_match, "description"),
        else_="comment",
    ).label("matched_in")
    rank_key = case(
        (key_exact, 3),
        (key_prefix_match, 2),
        (title_match, 1),
        else_=0,
    )
    relevance = func.ts_rank_cd(Task.search_vector, fts_query)

    stmt = (
        select(Task, Project, TaskStatus, matched_in, relevance.label("relevance"), rank_key)
        .join(Project, Project.id == Task.project_id)
        .join(TaskStatus, TaskStatus.id == Task.status_id)
        .where(
            Task.deleted_at.is_(None),
            not_orphan_condition(),
            Project.deleted_at.is_(None),
            Task.project_id.in_(visible_project_id_select(current.user)),
            or_(
                key_exact,
                key_prefix_match,
                task_fts_match,
                select(Comment.id)
                .where(
                    Comment.task_id == Task.id,
                    Comment.deleted_at.is_(None),
                    Comment.search_vector.op("@@")(fts_query),
                )
                .exists(),
            ),
        )
    )
    if project_id:
        stmt = stmt.where(Task.project_id.in_(project_id))
    if status_id:
        stmt = stmt.where(Task.status_id.in_(status_id))
    if assignee_id is not None:
        stmt = stmt.where(
            Task.assignee_id == parse_user_filter(assignee_id, "assignee_id", current.user.id)
        )
    if type == "task":
        stmt = stmt.where(Task.parent_task_id.is_(None))
    elif type == "subtask":
        stmt = stmt.where(Task.parent_task_id.is_not(None))
    if cursor is not None:
        rank, rank_relevance, task_id = _decode_cursor(cursor)
        stmt = stmt.where(
            or_(
                rank_key < rank,
                and_(rank_key == rank, relevance < rank_relevance),
                and_(rank_key == rank, relevance == rank_relevance, Task.id < task_id),
            )
        )
    effective_limit = min(limit, _MAX_LIMIT)
    stmt = stmt.order_by(rank_key.desc(), relevance.desc(), Task.id.desc()).limit(
        effective_limit + 1
    )
    rows = (await db.execute(stmt)).all()
    has_more = len(rows) > effective_limit
    rows = rows[:effective_limit]
    items: list[SearchResultRead] = []
    for task, project, status, hit_in, _rank_relevance, _rank in rows:
        items.append(
            SearchResultRead(
                task_id=task.id,
                key=f"{project.key_prefix}-{task.task_number}",
                title=task.title,
                status=status_summary(status),
                project_id=project.id,
                project_name=project.name,
                project_key=project.key_prefix,
                matched_in=hit_in,
            )
        )
    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        next_cursor = _encode_cursor(int(last[5]), float(last[4]), int(last[0].id))
    return SearchItems(items=items, next_cursor=next_cursor)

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
import hashlib
import json
import math
from typing import Literal

from fastapi import APIRouter, Query
from sqlalchemy import String, and_, case, exists, func, or_, select

from app.api.deps import Caller, DbSession
from app.errors import validation_error
from app.models import Comment, Project, Task, TaskAssignee, TaskStatus
from app.schemas.search import SearchItems, SearchResultRead
from app.schemas.statuses import status_summary
from app.services.authz import visible_project_id_select
from app.services.task_queries import parse_user_filter
from app.services.tasks import not_orphan_condition

router = APIRouter(tags=["search"])

_DEFAULT_LIMIT = 20
_MAX_LIMIT = 50
# Deterministic bound on user query text: NUL bytes are stripped (they are
# illegal in Postgres text binds and would 500 the query) and the result
# is truncated to this many characters.
_MAX_Q_LENGTH = 200
#: Cursors are short opaque tokens; anything longer is malformed by shape.
_MAX_CURSOR_LENGTH = 512
_CURSOR_VERSION = 1
SearchType = Literal["task", "subtask"]


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _cursor_fingerprint(
    query_text: str,
    project_id: list[int] | None,
    status_id: list[int] | None,
    assignee_id: str | None,
    search_type: SearchType | None,
) -> str:
    """Bind a cursor to the query and filters that produced it.

    Not a signature (there is no secret): a replayed cursor with different
    parameters is rejected as malformed instead of silently returning a
    nonsensical page. It is not an authorization token either - visibility
    is re-applied on every request.
    """
    payload = json.dumps(
        {
            "a": assignee_id,
            "p": sorted(project_id or []),
            "q": query_text,
            "s": sorted(status_id or []),
            "t": search_type,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _encode_cursor(rank: int, relevance: float, task_id: int, fingerprint: str) -> str:
    """Opaque, URL-safe cursor carrying one row's sort key and its binding."""
    payload = json.dumps(
        {"f": fingerprint, "i": task_id, "r": rank, "s": relevance, "v": _CURSOR_VERSION},
        separators=(",", ":"),
        sort_keys=True,
    )
    return base64.urlsafe_b64encode(payload.encode("ascii")).decode("ascii").rstrip("=")


def _decode_cursor(raw: str, fingerprint: str) -> tuple[int, float, int]:
    """Parse a cursor from :func:`_encode_cursor`; malformed input is a 422."""
    invalid = validation_error(
        "validation_error",
        "Request validation failed.",
        "cursor",
        "Use the next_cursor value from the previous page with the same query and filters.",
    )
    if len(raw) > _MAX_CURSOR_LENGTH:
        raise invalid
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except ValueError, binascii.Error, UnicodeError:
        raise invalid from None
    if not isinstance(payload, dict):
        raise invalid
    rank, relevance, task_id = payload.get("r"), payload.get("s"), payload.get("i")
    if (
        payload.get("v") != _CURSOR_VERSION
        or payload.get("f") != fingerprint
        or type(rank) is not int
        or not 0 <= rank <= 3
        or type(relevance) is not float
        or not math.isfinite(relevance)
        or relevance < 0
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
    ``next_cursor`` back as ``cursor`` for the following page. The cursor
    is opaque and bound to the same query and filters; it is not an
    authorization token (visibility is re-checked on every request).
    """
    query_text = q.replace("\x00", "").strip()[:_MAX_Q_LENGTH]
    if not query_text:
        return SearchItems(items=[])
    fingerprint = _cursor_fingerprint(query_text, project_id, status_id, assignee_id, type)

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
        wanted = parse_user_filter(assignee_id, "assignee_id", current.user.id)
        co_assignee = exists(
            select(1).where(TaskAssignee.task_id == Task.id, TaskAssignee.user_id == wanted)
        )
        stmt = stmt.where(or_(Task.assignee_id == wanted, co_assignee))
    if type == "task":
        stmt = stmt.where(Task.parent_task_id.is_(None))
    elif type == "subtask":
        stmt = stmt.where(Task.parent_task_id.is_not(None))
    if cursor is not None:
        rank, rank_relevance, task_id = _decode_cursor(cursor, fingerprint)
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
        next_cursor = _encode_cursor(int(last[5]), float(last[4]), int(last[0].id), fingerprint)
    return SearchItems(items=items, next_cursor=next_cursor)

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
"""

from __future__ import annotations

from fastapi import APIRouter, Query
from sqlalchemy import String, case, func, or_, select

from app.api.deps import Caller, DbSession
from app.api.schemas.common import Items
from app.api.schemas.search import SearchResultRead
from app.api.schemas.statuses import status_summary
from app.models import Comment, Project, Task, TaskStatus
from app.services.authz import visible_project_id_select
from app.services.tasks import not_orphan_condition

router = APIRouter(tags=["search"])

_DEFAULT_LIMIT = 20
_MAX_LIMIT = 50
# Deterministic bound on user query text: NUL bytes are stripped (they are
# illegal in Postgres text binds and would 500 the query) and the result
# is truncated to this many characters.
_MAX_Q_LENGTH = 200


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/search", response_model=Items[SearchResultRead])
async def search_tasks(
    db: DbSession,
    current: Caller,
    q: str = "",
    limit: int = Query(default=_DEFAULT_LIMIT, ge=1),
) -> Items[SearchResultRead]:
    """Search visible tasks by key, title, description, or comment text.

    NUL bytes are stripped and the query truncated to 200 characters
    (deterministic, documented bound); blank-after-strip yields no hits.
    """
    query_text = q.replace("\x00", "").strip()[:_MAX_Q_LENGTH]
    if not query_text:
        return Items(items=[])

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
    relevance = func.ts_rank_cd(Task.search_vector, fts_query).label("relevance")

    stmt = (
        select(Task, Project, TaskStatus, matched_in, relevance)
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
        .order_by(rank_key.desc(), relevance.desc(), Task.id.desc())
        .limit(min(limit, _MAX_LIMIT))
    )
    rows = (await db.execute(stmt)).all()
    items: list[SearchResultRead] = []
    for task, project, status, hit_in, _rank in rows:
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
    return Items(items=items)

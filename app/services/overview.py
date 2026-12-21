"""Project overview and status updates: content, history, discussion, authz.

Visibility follows the project rules: an invisible project is 404 on every
path, a visible project the caller cannot modify is 403. Viewers read the
overview, status history and discussion; members (and workspace admins)
write overview content, status updates and comments. A status update is
edited/deleted by its author or a project admin+; a status-update comment by
its author, exactly like task comments.

Resource links are validated here -- absolute http(s) URLs only, no
credentials, no control characters -- so a stored link can never become a
``javascript:`` target. Brief and status bodies are Lexical JSON; the plain
text is always derived server-side (app.editor_text).

Every write records an activity row in the same transaction and publishes it
after commit, so realtime, the inbox and webhook subscriptions observe
exactly the committed change. Activity changes never carry editor content.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from urllib.parse import urlsplit

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.editor_text import derive_text_or_422
from app.errors import conflict, forbidden, not_found, validation_error
from app.models import ActivityEvent as ActivityEventRow
from app.models import (
    Comment,
    CommentMention,
    Project,
    ProjectMember,
    ProjectOverview,
    ProjectResource,
    ProjectStatusUpdate,
    User,
    WorkspaceMember,
    utcnow,
)
from app.ordering import key_between
from app.schemas.comments import CommentCreate, CommentPatch, CommentRead, comment_read
from app.schemas.common import Items
from app.schemas.overview import (
    ProjectOverviewPatch,
    ProjectOverviewRead,
    ProjectResourceCreate,
    ProjectResourceOrder,
    ProjectResourcePatch,
    ProjectResourceRead,
    StatusUpdateCreate,
    StatusUpdatePatch,
    StatusUpdateRead,
    overview_read,
    resource_read,
    status_update_read,
)
from app.services.authz import has_role, require_project_role
from app.services.notifications import notify_users
from app.services.pagination import paginate
from app.services.tasks import publish_activity_row

#: Most resources one project may keep on its overview.
MAX_RESOURCES_PER_PROJECT = 100

#: Longest accepted resource URL (the column bound).
MAX_RESOURCE_URL_LENGTH = 2048

#: @username tokens, same conservative charset as task comments.
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.-])@([A-Za-z0-9][A-Za-z0-9_.-]{0,149})")
_MENTION_TRAILING = "._-"

_ALLOWED_URL_SCHEMES = frozenset({"http", "https"})


def mention_usernames(text: str) -> set[str]:
    """Usernames referenced by @tokens (lowercased, trailing punctuation stripped)."""
    names: set[str] = set()
    for match in _MENTION_RE.finditer(text or ""):
        name = match.group(1).rstrip(_MENTION_TRAILING)
        if name:
            names.add(name.lower())
    return names


def validate_resource_url(raw: str) -> str:
    """Return *raw* when it is a safe absolute http(s) URL, else raise 422.

    Only http/https, a non-empty host, no embedded credentials and no
    whitespace/control characters: a stored link is rendered as an anchor,
    so ``javascript:``/``data:`` and lookalikes must never reach the database.
    """
    url = raw.strip()
    if len(url) > MAX_RESOURCE_URL_LENGTH:
        raise _invalid_url("Use an absolute http(s) URL of at most 2048 characters.")
    # Cc covers ASCII controls, DEL and the C1 block (U+0080-U+009F), which
    # isspace() alone misses; a stored link must render as one clean anchor.
    if any(character.isspace() or unicodedata.category(character) == "Cc" for character in url):
        raise _invalid_url("The URL must not contain whitespace or control characters.")
    try:
        parts = urlsplit(url)
        # Accessing port (and hostname) validates the authority: a
        # non-numeric or out-of-range port raises instead of being stored.
        _port = parts.port
    except ValueError:
        raise _invalid_url("Use an absolute http(s) URL with a valid port.") from None
    if parts.scheme.lower() not in _ALLOWED_URL_SCHEMES:
        raise _invalid_url("Only http:// and https:// links are allowed.")
    if not parts.hostname:
        raise _invalid_url("Use an absolute http(s) URL with a host.")
    if parts.username is not None or parts.password is not None:
        raise _invalid_url("Remove the credentials from the URL.")
    return url


def _invalid_url(detail: str) -> Exception:
    return validation_error("invalid_resource_url", "Resource URL is invalid.", "url", detail)


def _version_conflict(kind: str) -> Exception:
    return conflict(
        "version_conflict", f"The {kind} changed since you loaded it; reload and retry."
    )


async def _overview_row(
    db: AsyncSession, project_id: int, *, lock: bool = False
) -> ProjectOverview | None:
    stmt = select(ProjectOverview).where(ProjectOverview.project_id == project_id)
    if lock:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def _resource_rows(db: AsyncSession, project_id: int) -> list[ProjectResource]:
    return list(
        (
            await db.scalars(
                select(ProjectResource)
                .where(ProjectResource.project_id == project_id)
                .order_by(ProjectResource.position_key, ProjectResource.id)
            )
        ).all()
    )


async def _latest_status_update(db: AsyncSession, project_id: int) -> ProjectStatusUpdate | None:
    return await db.scalar(
        select(ProjectStatusUpdate)
        .where(ProjectStatusUpdate.project_id == project_id)
        .order_by(ProjectStatusUpdate.id.desc())
        .limit(1)
    )


async def _users_by_id(db: AsyncSession, ids: Iterable[int]) -> dict[int, User]:
    wanted = {user_id for user_id in ids if user_id is not None}
    if not wanted:
        return {}
    users = (await db.scalars(select(User).where(User.id.in_(wanted)))).all()
    return {user.id: user for user in users}


def _resources_read(
    rows: Sequence[ProjectResource], creators: dict[int, User]
) -> list[ProjectResourceRead]:
    return [
        resource_read(
            row, creators.get(row.created_by_id) if row.created_by_id is not None else None
        )
        for row in rows
    ]


async def get_overview(db: AsyncSession, user: User, project_id: int) -> ProjectOverviewRead:
    """Project overview content, resources and latest health (viewer+)."""
    project, _role = await require_project_role(db, user, project_id, "viewer")
    row = await _overview_row(db, project.id)
    resources = await _resource_rows(db, project.id)
    latest = await _latest_status_update(db, project.id)
    updated_by = (
        await _users_by_id(db, {row.updated_by_id})
        if row is not None and row.updated_by_id is not None
        else {}
    )
    creators = await _users_by_id(
        db, {resource.created_by_id for resource in resources if resource.created_by_id}
    )
    return overview_read(
        project.id,
        row,
        resources=_resources_read(resources, creators),
        health=latest.state if latest is not None else None,  # type: ignore[arg-type]
        latest=latest,
        updated_by=(
            updated_by.get(row.updated_by_id) if row is not None and row.updated_by_id else None
        ),
    )


async def update_overview(
    db: AsyncSession, user: User, project_id: int, payload: ProjectOverviewPatch
) -> ProjectOverviewRead:
    """Edit the brief/key facts (member+), version-checked, activity-recorded."""
    project, _role = await require_project_role(db, user, project_id, "member")
    row = await _overview_row(db, project.id, lock=True)
    if row is None:
        # First write: the absent row cannot be locked, so insert one
        # conflict-tolerantly and re-read it under the lock. A concurrent
        # first write blocks here until the winner commits, then reads the
        # committed row and fails the version check below (409, never a 500).
        await db.execute(
            pg_insert(ProjectOverview)
            .values(project_id=project.id, brief_text="", key_facts=[], version=1)
            .on_conflict_do_nothing(index_elements=["project_id"])
        )
        row = await _overview_row(db, project.id, lock=True)
        assert row is not None  # the upsert above guarantees the row exists
    if payload.version != row.version:
        raise _version_conflict("project overview")
    data = payload.model_dump(exclude_unset=True)
    changed: dict[str, object] = {}
    if "brief_json" in data:
        brief = data["brief_json"]
        assert brief is None or isinstance(brief, dict)
        brief_text = derive_text_or_422(brief, "brief_json")
        if brief != row.brief_json or brief_text != row.brief_text:
            row.brief_json = brief
            row.brief_text = brief_text
            changed["brief"] = True
    if "key_facts" in data:
        facts = data["key_facts"] or []
        if facts != row.key_facts:
            row.key_facts = facts
            changed["key_facts"] = True
    if changed:
        row.version += 1
        row.updated_by_id = user.id
        activity = await record_activity(
            db,
            workspace_id=project.workspace_id,
            project_id=project.id,
            task_id=None,
            actor_id=user.id,
            verb="project.overview_updated",
            changes=changed,
        )
        await db.commit()
        await publish_activity_row(db, activity)
    else:
        await db.commit()
    return await get_overview(db, user, project.id)


async def _owned_resource(db: AsyncSession, project_id: int, resource_id: int) -> ProjectResource:
    row = await db.get(ProjectResource, resource_id)
    if row is None or row.project_id != project_id:
        raise not_found("Resource")
    return row


async def _next_resource_key(db: AsyncSession, project_id: int) -> str:
    last = await db.scalar(
        select(ProjectResource.position_key)
        .where(ProjectResource.project_id == project_id)
        .order_by(ProjectResource.position_key.desc())
        .limit(1)
    )
    return key_between(last, None)


async def add_resource(
    db: AsyncSession, user: User, project_id: int, payload: ProjectResourceCreate
) -> ProjectResourceRead:
    """Add a resource link (member+); the URL is validated before storage."""
    project, _role = await require_project_role(db, user, project_id, "member")
    count = await db.scalar(
        select(func.count())
        .select_from(ProjectResource)
        .where(ProjectResource.project_id == project.id)
    )
    if int(count or 0) >= MAX_RESOURCES_PER_PROJECT:
        raise conflict(
            "resource_limit",
            f"A project can have at most {MAX_RESOURCES_PER_PROJECT} resources.",
        )
    row = ProjectResource(
        project_id=project.id,
        label=payload.label,
        url=validate_resource_url(payload.url),
        position_key=await _next_resource_key(db, project.id),
        created_by_id=user.id,
    )
    db.add(row)
    await db.flush()
    activity = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="project.resource_added",
        changes={"resource_id": row.id, "label": row.label},
    )
    await db.commit()
    await publish_activity_row(db, activity)
    return resource_read(row, user)


async def update_resource(
    db: AsyncSession,
    user: User,
    project_id: int,
    resource_id: int,
    payload: ProjectResourcePatch,
) -> ProjectResourceRead:
    """Rename or re-target a resource (member+); unknown ids are 404."""
    project, _role = await require_project_role(db, user, project_id, "member")
    row = await _owned_resource(db, project.id, resource_id)
    data = payload.model_dump(exclude_unset=True)
    changed: dict[str, object] = {}
    if data.get("label") is not None and data["label"] != row.label:
        row.label = data["label"]
        changed["label"] = row.label
    if data.get("url") is not None:
        url = validate_resource_url(data["url"])
        if url != row.url:
            row.url = url
            changed["url"] = True
    if changed:
        activity = await record_activity(
            db,
            workspace_id=project.workspace_id,
            project_id=project.id,
            task_id=None,
            actor_id=user.id,
            verb="project.resource_updated",
            changes={"resource_id": row.id, **changed},
        )
        await db.commit()
        await publish_activity_row(db, activity)
    else:
        await db.commit()
    creator = None
    if row.created_by_id is not None:
        creator = (await _users_by_id(db, {row.created_by_id})).get(row.created_by_id)
    return resource_read(row, creator)


async def delete_resource(db: AsyncSession, user: User, project_id: int, resource_id: int) -> None:
    """Remove a resource link (member+); unknown ids are 404."""
    project, _role = await require_project_role(db, user, project_id, "member")
    row = await _owned_resource(db, project.id, resource_id)
    activity = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="project.resource_removed",
        changes={"resource_id": row.id, "label": row.label},
    )
    await db.delete(row)
    await db.commit()
    await publish_activity_row(db, activity)


async def reorder_resources(
    db: AsyncSession, user: User, project_id: int, payload: ProjectResourceOrder
) -> Items[ProjectResourceRead]:
    """Rewrite the resource order from a complete permutation (member+)."""
    project, _role = await require_project_role(db, user, project_id, "member")
    rows = await _resource_rows(db, project.id)
    by_id = {row.id: row for row in rows}
    requested = payload.resource_ids
    if len(set(requested)) != len(requested) or set(requested) != set(by_id):
        raise validation_error(
            "invalid_resource_order",
            "Resource order must list every resource exactly once.",
            "resource_ids",
            "Send the complete set of this project's resource ids in the new order.",
        )
    previous: str | None = None
    for resource_id in requested:
        row = by_id[resource_id]
        row.position_key = key_between(previous, None)
        previous = row.position_key
    activity = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="project.resources_reordered",
        changes={"resource_ids": requested},
    )
    await db.commit()
    await publish_activity_row(db, activity)
    creators = await _users_by_id(
        db, {row.created_by_id for row in rows if row.created_by_id is not None}
    )
    ordered = [by_id[resource_id] for resource_id in requested]
    return Items(items=_resources_read(ordered, creators))


async def _comment_counts(db: AsyncSession, update_ids: Sequence[int]) -> dict[int, int]:
    if not update_ids:
        return {}
    rows = await db.execute(
        select(Comment.status_update_id, func.count())
        .where(
            Comment.status_update_id.in_(update_ids),
            Comment.deleted_at.is_(None),
            Comment.parent_comment_id.is_(None),
        )
        .group_by(Comment.status_update_id)
    )
    counts: dict[int, int] = {}
    for update_id, count in rows.all():
        if update_id is not None:
            counts[int(update_id)] = int(count)
    return counts


async def _status_update_read(
    db: AsyncSession, row: ProjectStatusUpdate, author: User
) -> StatusUpdateRead:
    counts = await _comment_counts(db, [row.id])
    return status_update_read(row, author, comment_count=counts.get(row.id, 0))


async def list_status_updates(
    db: AsyncSession,
    user: User,
    project_id: int,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> Items[StatusUpdateRead]:
    """Status-update history, newest first (viewer+), optionally paged."""
    project, _role = await require_project_role(db, user, project_id, "viewer")
    rows = list(
        (
            await db.scalars(
                paginate(
                    select(ProjectStatusUpdate)
                    .where(ProjectStatusUpdate.project_id == project.id)
                    .order_by(ProjectStatusUpdate.id.desc()),
                    limit=limit,
                    offset=offset,
                )
            )
        ).all()
    )
    authors = await _users_by_id(db, {row.author_id for row in rows})
    counts = await _comment_counts(db, [row.id for row in rows])
    return Items(
        items=[
            status_update_read(row, authors[row.author_id], comment_count=counts.get(row.id, 0))
            for row in rows
        ]
    )


async def _owned_status_update(
    db: AsyncSession, project_id: int, update_id: int
) -> ProjectStatusUpdate:
    row = await db.get(ProjectStatusUpdate, update_id)
    if row is None or row.project_id != project_id:
        raise not_found("Status update")
    return row


async def _locked_status_update(
    db: AsyncSession, project_id: int, update_id: int
) -> ProjectStatusUpdate:
    """Lock one status update and re-read it (edits/deletes serialise on it)."""
    row = await db.scalar(
        select(ProjectStatusUpdate)
        .where(
            ProjectStatusUpdate.id == update_id,
            ProjectStatusUpdate.project_id == project_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise not_found("Status update")
    return row


async def get_status_update(
    db: AsyncSession, user: User, project_id: int, update_id: int
) -> StatusUpdateRead:
    """One status update with its author and comment count (viewer+)."""
    project, _role = await require_project_role(db, user, project_id, "viewer")
    row = await _owned_status_update(db, project.id, update_id)
    author = await db.get(User, row.author_id)
    assert author is not None
    return await _status_update_read(db, row, author)


async def _project_member_recipients(
    db: AsyncSession, project_id: int, *, exclude_user_id: int
) -> list[User]:
    return list(
        (
            await db.scalars(
                select(User)
                .join(ProjectMember, ProjectMember.user_id == User.id)
                .where(
                    ProjectMember.project_id == project_id,
                    User.id != exclude_user_id,
                    User.is_disabled.is_(False),
                )
                .order_by(User.id)
            )
        ).all()
    )


def _project_url(project: Project) -> str:
    return f"/projects/{project.id}?view=overview"


async def create_status_update(
    db: AsyncSession, user: User, project_id: int, payload: StatusUpdateCreate
) -> StatusUpdateRead:
    """Post a status update (member+); project members are notified."""
    project, _role = await require_project_role(db, user, project_id, "member")
    body_text = derive_text_or_422(payload.body_json, "body_json")
    row = ProjectStatusUpdate(
        project_id=project.id,
        author_id=user.id,
        state=payload.state,
        title=payload.title,
        body_json=payload.body_json,
        body_text=body_text,
    )
    db.add(row)
    await db.flush()
    activity = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="project.status_update_created",
        changes={"status_update_id": row.id, "state": row.state},
    )
    recipients = await _project_member_recipients(db, project.id, exclude_user_id=user.id)
    await notify_users(
        db,
        recipients,
        type="project_update",
        title=f"{user.display_name} posted a status update on {project.name}",
        body=" ".join(body_text.split())[:400] or row.title,
        project_id=project.id,
        task_id=None,
        activity_id=activity.id,
        actor_id=user.id,
        url_path=_project_url(project),
        payload={
            "project_name": project.name,
            "status_update_id": row.id,
            "state": row.state,
            "actor_name": user.display_name,
        },
    )
    await db.commit()
    await publish_activity_row(db, activity)
    await db.refresh(row)
    return await _status_update_read(db, row, user)


def _may_edit_status_update(row: ProjectStatusUpdate, user: User, role: str) -> bool:
    return row.author_id == user.id or has_role(role, "admin")


async def update_status_update(
    db: AsyncSession,
    user: User,
    project_id: int,
    update_id: int,
    payload: StatusUpdatePatch,
) -> StatusUpdateRead:
    """Edit a status update (author or project admin+), version-checked."""
    project, role = await require_project_role(db, user, project_id, "member")
    row = await _locked_status_update(db, project.id, update_id)
    if not _may_edit_status_update(row, user, role):
        raise forbidden()
    if payload.version != row.version:
        raise _version_conflict("status update")
    data = payload.model_dump(exclude_unset=True)
    changed: dict[str, object] = {}
    if data.get("state") is not None and data["state"] != row.state:
        row.state = data["state"]
        changed["state"] = row.state
    if data.get("title") is not None and data["title"] != row.title:
        row.title = data["title"]
        changed["title"] = row.title
    if "body_json" in data:
        body_text = derive_text_or_422(data["body_json"], "body_json")
        if data["body_json"] != row.body_json or body_text != row.body_text:
            row.body_json = data["body_json"]
            row.body_text = body_text
            changed["body"] = True
    if changed:
        row.version += 1
        row.edited_at = utcnow()
        activity = await record_activity(
            db,
            workspace_id=project.workspace_id,
            project_id=project.id,
            task_id=None,
            actor_id=user.id,
            verb="project.status_update_edited",
            changes={"status_update_id": row.id, **changed},
        )
        await db.commit()
        await publish_activity_row(db, activity)
        await db.refresh(row)
    else:
        await db.commit()
    author = await db.get(User, row.author_id)
    assert author is not None
    return await _status_update_read(db, row, author)


async def delete_status_update(
    db: AsyncSession, user: User, project_id: int, update_id: int
) -> None:
    """Delete a status update and its discussion (author or project admin+)."""
    project, role = await require_project_role(db, user, project_id, "member")
    row = await _locked_status_update(db, project.id, update_id)
    if not _may_edit_status_update(row, user, role):
        raise forbidden()
    activity = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="project.status_update_deleted",
        changes={"status_update_id": row.id},
    )
    await db.delete(row)
    await db.commit()
    await publish_activity_row(db, activity)


async def list_status_update_comments(
    db: AsyncSession,
    user: User,
    project_id: int,
    update_id: int,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> Items[CommentRead]:
    """Discussion on one status update, oldest first (viewer+)."""
    project, _role = await require_project_role(db, user, project_id, "viewer")
    row = await _owned_status_update(db, project.id, update_id)
    comments = list(
        (
            await db.scalars(
                paginate(
                    select(Comment)
                    .where(
                        Comment.status_update_id == row.id,
                        Comment.deleted_at.is_(None),
                    )
                    .order_by(Comment.created_at, Comment.id),
                    limit=limit,
                    offset=offset,
                )
            )
        ).all()
    )
    authors = await _users_by_id(db, {comment.author_id for comment in comments})
    return Items(items=[comment_read(comment, authors[comment.author_id]) for comment in comments])


async def _mentionable_users(
    db: AsyncSession, project: Project, usernames: set[str], actor_id: int
) -> list[User]:
    """Users named in the text who can already see the project (never the actor)."""
    if not usernames:
        return []
    candidates = (
        await db.scalars(
            select(User).where(
                func.lower(User.username).in_(usernames),
                User.is_disabled.is_(False),
                User.id != actor_id,
            )
        )
    ).all()
    if not candidates:
        return []
    project_member_ids = set(
        (
            await db.scalars(
                select(ProjectMember.user_id).where(ProjectMember.project_id == project.id)
            )
        ).all()
    )
    workspace_admin_ids = set(
        (
            await db.scalars(
                select(WorkspaceMember.user_id).where(
                    WorkspaceMember.workspace_id == project.workspace_id,
                    WorkspaceMember.role.in_(("owner", "admin")),
                )
            )
        ).all()
    )
    return [
        candidate
        for candidate in candidates
        if candidate.id in project_member_ids
        or candidate.id in workspace_admin_ids
        or candidate.is_instance_admin
    ]


async def _sync_mentions(
    db: AsyncSession, comment: Comment, project: Project, actor: User, text: str
) -> list[User]:
    existing_ids = set(
        (
            await db.scalars(
                select(CommentMention.user_id).where(CommentMention.comment_id == comment.id)
            )
        ).all()
    )
    await db.execute(delete(CommentMention).where(CommentMention.comment_id == comment.id))
    users = await _mentionable_users(db, project, mention_usernames(text), actor.id)
    for mentioned in users:
        db.add(CommentMention(comment_id=comment.id, user_id=mentioned.id))
    return [mentioned for mentioned in users if mentioned.id not in existing_ids]


def _mention_payload(
    user: User, project: Project, update: ProjectStatusUpdate, excerpt: str
) -> dict[str, object]:
    return {
        "project_name": project.name,
        "status_update_id": update.id,
        "status_update_title": update.title,
        "actor_name": user.display_name,
        "comment_excerpt": " ".join(excerpt.split())[:400],
    }


async def _notify_status_update_mentions(
    db: AsyncSession,
    *,
    project: Project,
    update: ProjectStatusUpdate,
    actor: User,
    mentioned: Sequence[User],
    activity_id: int | None,
    excerpt: str,
) -> None:
    if not mentioned:
        return
    await notify_users(
        db,
        mentioned,
        type="mention",
        title=f"{actor.display_name} mentioned you on {project.name}",
        body=" ".join(excerpt.split())[:400],
        project_id=project.id,
        task_id=None,
        activity_id=activity_id,
        actor_id=actor.id,
        url_path=_project_url(project),
        payload=_mention_payload(actor, project, update, excerpt),
    )


async def add_status_update_comment(
    db: AsyncSession,
    user: User,
    project_id: int,
    update_id: int,
    payload: CommentCreate,
) -> CommentRead:
    """Comment on a status update (member+); @mentions fan out notifications."""
    project, _role = await require_project_role(db, user, project_id, "member")
    update = await _owned_status_update(db, project.id, update_id)
    if payload.parent_comment_id is not None:
        parent = await db.get(Comment, payload.parent_comment_id)
        if parent is None or parent.deleted_at is not None or parent.status_update_id != update.id:
            raise validation_error(
                "invalid_parent_comment",
                "That comment does not belong to this status update.",
                "parent_comment_id",
                "Reply to a live comment on the same status update.",
            )
        if parent.parent_comment_id is not None:
            raise validation_error(
                "reply_depth",
                "Replies are one level deep.",
                "parent_comment_id",
                "Reply to the top-level comment instead.",
            )
    body_text = derive_text_or_422(payload.body_json, "body_json")
    comment = Comment(
        status_update_id=update.id,
        author_id=user.id,
        parent_comment_id=payload.parent_comment_id,
        body_json=payload.body_json,
        body_text=body_text,
    )
    db.add(comment)
    await db.flush()
    newly_mentioned = await _sync_mentions(db, comment, project, user, body_text)
    activity = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb="comment.added",
        changes={"comment_id": comment.id, "status_update_id": update.id},
    )
    mention_row: ActivityEventRow | None = None
    if newly_mentioned:
        mention_row = await record_activity(
            db,
            workspace_id=project.workspace_id,
            project_id=project.id,
            task_id=None,
            actor_id=user.id,
            verb="comment.mentioned",
            changes={
                "comment_id": comment.id,
                "status_update_id": update.id,
                "mentioned_user_ids": [mentioned.id for mentioned in newly_mentioned],
            },
        )
        await _notify_status_update_mentions(
            db,
            project=project,
            update=update,
            actor=user,
            mentioned=newly_mentioned,
            activity_id=mention_row.id,
            excerpt=body_text,
        )
    mentioned_ids = {mentioned.id for mentioned in newly_mentioned}
    if update.author_id != user.id and update.author_id not in mentioned_ids:
        author = await db.get(User, update.author_id)
        if author is not None and not author.is_disabled:
            await notify_users(
                db,
                [author],
                type="comment",
                title=f"{user.display_name} commented on your status update",
                body=" ".join(body_text.split())[:400],
                project_id=project.id,
                task_id=None,
                activity_id=activity.id,
                actor_id=user.id,
                url_path=_project_url(project),
                payload={
                    "project_name": project.name,
                    "status_update_id": update.id,
                    "status_update_title": update.title,
                    "actor_name": user.display_name,
                    "comment_excerpt": " ".join(body_text.split())[:400],
                },
            )
    await db.commit()
    await publish_activity_row(db, activity)
    if mention_row is not None:
        await publish_activity_row(db, mention_row)
    await db.refresh(comment)
    return comment_read(comment, user)


async def _locked_status_comment(
    db: AsyncSession, project_id: int, update_id: int, comment_id: int
) -> tuple[Comment, ProjectStatusUpdate]:
    """Lock a live status-update comment and re-read it (no stale ORM state)."""
    update = await _owned_status_update(db, project_id, update_id)
    comment = await db.scalar(
        select(Comment)
        .where(Comment.id == comment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if comment is None or comment.deleted_at is not None or comment.status_update_id != update.id:
        raise not_found("Comment")
    return comment, update


async def update_status_update_comment(
    db: AsyncSession,
    user: User,
    project_id: int,
    update_id: int,
    comment_id: int,
    payload: CommentPatch,
) -> CommentRead:
    """Edit one's own status-update comment (author-only, member+)."""
    project, _role = await require_project_role(db, user, project_id, "member")
    comment, update = await _locked_status_comment(db, project.id, update_id, comment_id)
    if comment.author_id != user.id:
        raise forbidden()
    if "body_json" in payload.model_fields_set:
        body_text = derive_text_or_422(payload.body_json, "body_json")
        comment.body_json = payload.body_json
        comment.body_text = body_text
        comment.edited_at = utcnow()
        newly_mentioned = await _sync_mentions(db, comment, project, user, body_text)
        activity = await record_activity(
            db,
            workspace_id=project.workspace_id,
            project_id=project.id,
            task_id=None,
            actor_id=user.id,
            verb="comment.edited",
            changes={"comment_id": comment.id, "status_update_id": update.id},
        )
        mention_row: ActivityEventRow | None = None
        if newly_mentioned:
            # A mention added by editing notifies exactly like a new one.
            mention_row = await record_activity(
                db,
                workspace_id=project.workspace_id,
                project_id=project.id,
                task_id=None,
                actor_id=user.id,
                verb="comment.mentioned",
                changes={
                    "comment_id": comment.id,
                    "status_update_id": update.id,
                    "mentioned_user_ids": [mentioned.id for mentioned in newly_mentioned],
                },
            )
            await _notify_status_update_mentions(
                db,
                project=project,
                update=update,
                actor=user,
                mentioned=newly_mentioned,
                activity_id=mention_row.id,
                excerpt=body_text,
            )
        await db.commit()
        await publish_activity_row(db, activity)
        if mention_row is not None:
            await publish_activity_row(db, mention_row)
        await db.refresh(comment)
    return comment_read(comment, user)


async def delete_status_update_comment(
    db: AsyncSession, user: User, project_id: int, update_id: int, comment_id: int
) -> None:
    """Soft-delete one's own status-update comment and its replies (author-only)."""
    project, _role = await require_project_role(db, user, project_id, "member")
    comment, update = await _locked_status_comment(db, project.id, update_id, comment_id)
    if comment.author_id != user.id:
        raise forbidden()
    now = utcnow()
    comment.deleted_at = now
    doomed = [comment]
    replies = (
        await db.scalars(
            select(Comment)
            .where(Comment.parent_comment_id == comment.id, Comment.deleted_at.is_(None))
            .with_for_update()
        )
    ).all()
    for reply in replies:
        reply.deleted_at = now
        doomed.append(reply)
    rows = []
    for doomed_comment in doomed:
        rows.append(
            await record_activity(
                db,
                workspace_id=project.workspace_id,
                project_id=project.id,
                task_id=None,
                actor_id=user.id,
                verb="comment.deleted",
                changes={"comment_id": doomed_comment.id, "status_update_id": update.id},
            )
        )
    await db.commit()
    for row in rows:
        await publish_activity_row(db, row)

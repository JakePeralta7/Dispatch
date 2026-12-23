"""Durable notification records and task-event fan-out.

The in-app inbox remains derived from ``activity_event``; this module writes
the durable ``notification`` rows that the email/digest pipeline and future
in-app consumers need. Every fan-out is idempotent per (user, activity) via
the partial unique index, and recipients are resolved from the existing task
relationships (assignee, creator, watchers) with the acting user excluded.

Suppression is read at delivery time, not write time: a user who mutes a
project after the event still receives nothing, and unmuting does not
resurrect already-delivered mail. No secret or SMTP configuration enters this
module, so it is safe to call inside task mutations' transactions.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import exists, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Notification,
    NotificationMute,
    NotificationPreference,
    Project,
    Task,
    TaskAssignee,
    TaskWatcher,
    User,
)
from app.services.authz import visible_project_id_select

logger = logging.getLogger("dispatch.notifications")


@dataclass(frozen=True, slots=True)
class PreferenceValues:
    """Effective routing values (row or documented defaults)."""

    in_app_enabled: bool = True
    email_enabled: bool = True
    push_enabled: bool = True
    digest_cadence: str = "daily"
    digest_hour: int = 8
    timezone: str = "UTC"
    version: int = 1


DEFAULT_PREFERENCE = PreferenceValues()


def preference_values(row: NotificationPreference | None) -> PreferenceValues:
    """Coerce a stored preference row (or None) into the effective values."""
    if row is None:
        return DEFAULT_PREFERENCE
    return PreferenceValues(
        in_app_enabled=bool(row.in_app_enabled),
        email_enabled=bool(row.email_enabled),
        push_enabled=bool(row.push_enabled),
        digest_cadence=str(row.digest_cadence),
        digest_hour=int(row.digest_hour),
        timezone=str(row.timezone),
        version=int(row.version),
    )


async def get_preference_row(db: AsyncSession, user_id: int) -> NotificationPreference | None:
    return await db.get(NotificationPreference, user_id)


async def muted_targets(
    db: AsyncSession, user_id: int, *, project_id: int | None, task_id: int | None
) -> bool:
    """Whether a project or task mute suppresses this delivery for the user."""
    conditions = []
    if project_id is not None:
        conditions.append(NotificationMute.project_id == project_id)
    if task_id is not None:
        conditions.append(NotificationMute.task_id == task_id)
    if not conditions:
        return False
    return bool(
        await db.scalar(
            select(exists().where(NotificationMute.user_id == user_id, or_(*conditions)))
        )
    )


async def user_can_access_project(db: AsyncSession, user: User, project_id: int) -> bool:
    """Whether *user* may still see *project_id* (the canonical 404 rule).

    Reuses :func:`visible_project_id_select` so instance-admin,
    workspace-admin and project-member bypass logic is never duplicated.
    """
    return (
        await db.scalar(
            select(Project.id).where(
                Project.id == project_id,
                Project.id.in_(visible_project_id_select(user)),
            )
        )
    ) is not None


async def task_recipients(
    db: AsyncSession,
    task: Task,
    *,
    exclude_user_ids: Iterable[int] = (),
) -> list[User]:
    """Active users watching or owning a task who can still see its project.

    Assignment and watcher rows outlive membership removal, so candidates are
    re-authorized against current project visibility before any notification
    (and therefore any email) is written for them.
    """
    excluded = set(exclude_user_ids)
    ids: set[int] = set()
    if task.assignee_id is not None:
        ids.add(task.assignee_id)
    if task.creator_id is not None:
        ids.add(task.creator_id)
    ids.update(
        (await db.scalars(select(TaskWatcher.user_id).where(TaskWatcher.task_id == task.id))).all()
    )
    # Multi-assignee (E17): co-assignees are recipients too, not just the
    # primary mirrored on Task.assignee_id.
    ids.update(
        (
            await db.scalars(select(TaskAssignee.user_id).where(TaskAssignee.task_id == task.id))
        ).all()
    )
    ids.difference_update(excluded)
    if not ids:
        return []
    candidates = (
        await db.scalars(
            select(User).where(User.id.in_(ids), User.is_disabled.is_(False)).order_by(User.id)
        )
    ).all()
    return [user for user in candidates if await user_can_access_project(db, user, task.project_id)]


async def create_notification(
    db: AsyncSession,
    *,
    user_id: int,
    type: str,
    title: str,
    project_id: int | None = None,
    task_id: int | None = None,
    activity_id: int | None = None,
    actor_id: int | None = None,
    body: str | None = None,
    url_path: str | None = None,
    payload: dict[str, object] | None = None,
) -> Notification | None:
    """Insert one durable notification, ignoring an exact activity replay.

    Uses ON CONFLICT DO NOTHING against the partial (user, activity) unique
    index instead of catching an IntegrityError: a savepoint-less rollback
    would discard the caller's task mutation, so the insert itself must be
    conflict-tolerant.
    """
    values: dict[str, object] = {
        "user_id": user_id,
        "type": type,
        "project_id": project_id,
        "task_id": task_id,
        "activity_id": activity_id,
        "actor_id": actor_id,
        "title": title[:300],
        "body": body,
        "url_path": url_path,
        "payload": payload or {},
    }
    if activity_id is not None:
        row_id = await db.scalar(
            pg_insert(Notification)
            .values(**values)
            .on_conflict_do_nothing(
                index_elements=["user_id", "activity_id"],
                index_where=Notification.activity_id.is_not(None),
            )
            .returning(Notification.id)
        )
        return await db.get(Notification, row_id) if row_id is not None else None
    row = Notification(**values)
    db.add(row)
    await db.flush()
    return row


def task_key(project: Project, task: Task) -> str:
    return f"{project.key_prefix}-{task.task_number}"


def task_url_path(project: Project, task: Task) -> str:
    return f"/projects/{project.id}?task={task.id}"


def _excerpt(text: str, limit: int = 400) -> str:
    collapsed = " ".join(text.split())
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1] + "\u2026"


async def notify_users(
    db: AsyncSession,
    users: Sequence[User],
    *,
    type: str,
    title: str,
    body: str | None,
    project_id: int | None,
    task_id: int | None,
    activity_id: int | None,
    actor_id: int | None,
    url_path: str | None,
    payload: dict[str, object] | None = None,
) -> list[Notification]:
    """Fan one event out to *users* (idempotent per user/activity)."""
    created: list[Notification] = []
    for user in users:
        row = await create_notification(
            db,
            user_id=user.id,
            type=type,
            title=title,
            project_id=project_id,
            task_id=task_id,
            activity_id=activity_id,
            actor_id=actor_id,
            body=body,
            url_path=url_path,
            payload=payload,
        )
        if row is not None:
            created.append(row)
    return created


async def notify_task_event(
    db: AsyncSession,
    *,
    task: Task,
    project: Project,
    actor: User | None,
    type: str,
    title: str,
    body: str | None,
    activity_id: int | None = None,
    exclude_user_ids: Iterable[int] = (),
    payload: dict[str, object] | None = None,
) -> list[Notification]:
    """Deliver one task event to its assignee/creator/watchers (minus actor)."""
    excluded = set(exclude_user_ids)
    if actor is not None:
        excluded.add(actor.id)
    recipients = await task_recipients(db, task, exclude_user_ids=excluded)
    key = task_key(project, task)
    merged_payload: dict[str, object] = {"task_key": key, "task_title": task.title}
    if actor is not None:
        merged_payload["actor_name"] = actor.display_name
    if payload:
        merged_payload.update(payload)
    return await notify_users(
        db,
        recipients,
        type=type,
        title=title,
        body=body,
        project_id=project.id,
        task_id=task.id,
        activity_id=activity_id,
        actor_id=actor.id if actor is not None else None,
        url_path=task_url_path(project, task),
        payload=merged_payload,
    )


async def notify_assignees(
    db: AsyncSession,
    *,
    task: Task,
    project: Project,
    actor: User,
    user_ids: Iterable[int],
    activity_id: int | None = None,
) -> list[Notification]:
    """Notify newly assigned users (primary or co-assignees), never the actor."""
    wanted = {user_id for user_id in user_ids if user_id != actor.id}
    if not wanted:
        return []
    assignees = list(
        (
            await db.scalars(
                select(User)
                .where(User.id.in_(wanted), User.is_disabled.is_(False))
                .order_by(User.id)
            )
        ).all()
    )
    if not assignees:
        return []
    key = task_key(project, task)
    return await notify_users(
        db,
        assignees,
        type="assignment",
        title=f"{actor.display_name} assigned you {key}",
        body=task.title,
        project_id=project.id,
        task_id=task.id,
        activity_id=activity_id,
        actor_id=actor.id,
        url_path=task_url_path(project, task),
        payload={
            "task_key": key,
            "task_title": task.title,
            "actor_name": actor.display_name,
        },
    )


async def notify_mentions(
    db: AsyncSession,
    *,
    task: Task,
    project: Project,
    actor: User,
    mentioned: Sequence[User],
    activity_id: int | None,
    excerpt: str,
) -> list[Notification]:
    """Mention notifications (one per newly mentioned user, linked to event)."""
    key = task_key(project, task)
    return await notify_users(
        db,
        mentioned,
        type="mention",
        title=f"{actor.display_name} mentioned you in {key}",
        body=_excerpt(excerpt),
        project_id=project.id,
        task_id=task.id,
        activity_id=activity_id,
        actor_id=actor.id,
        url_path=task_url_path(project, task),
        payload={
            "task_key": key,
            "task_title": task.title,
            "actor_name": actor.display_name,
            "comment_excerpt": _excerpt(excerpt),
        },
    )

"""Notification preferences, mutes, unsubscribe tokens and action tokens.

All bearer secrets in this module are random URL-safe strings whose SHA-256
is the only stored form: the unsubscribe footer token (reusable until it
expires, so one old email cannot invalidate every other footer) and the
single-use password-reset/invitation tokens (locked and stamped on
redemption). Preferences are optimistically versioned like the rest of the
app's mutable singletons, and a missing row means the documented defaults.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.errors import conflict, not_found
from app.models import (
    EmailActionToken,
    Notification,
    NotificationMute,
    NotificationPreference,
    NotificationUnsubscribeToken,
    Project,
    Task,
    User,
    utcnow,
)
from app.services.authz import visible_project_id_select
from app.services.notifications import PreferenceValues, preference_values

UNSUBSCRIBE_TOKEN_PREFIX = "dnu_"
ACTION_TOKEN_PREFIX = "dna_"
UNSUBSCRIBE_TOKEN_TTL = timedelta(days=365)
PASSWORD_RESET_TTL = timedelta(minutes=60)
INVITATION_TTL = timedelta(days=7)


def hash_bearer(plaintext: str) -> str:
    """SHA-256 hex of a bearer token (the only stored representation)."""
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class MuteRead:
    """One mute with the display names the UI needs (joined at read time)."""

    id: int
    project_id: int | None
    project_name: str | None
    task_id: int | None
    task_key: str | None
    task_title: str | None
    created_at: datetime


async def read_preference(db: AsyncSession, user_id: int) -> PreferenceValues:
    return preference_values(await db.get(NotificationPreference, user_id))


async def _locked_preference(db: AsyncSession, user_id: int) -> NotificationPreference | None:
    return await db.scalar(
        select(NotificationPreference)
        .where(NotificationPreference.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def update_preference(
    db: AsyncSession,
    user_id: int,
    *,
    expected_version: int,
    in_app_enabled: bool | None = None,
    email_enabled: bool | None = None,
    push_enabled: bool | None = None,
    digest_cadence: str | None = None,
    digest_hour: int | None = None,
    timezone: str | None = None,
) -> PreferenceValues:
    """Apply a versioned preference patch (409 on a stale version)."""
    row = await _locked_preference(db, user_id)
    if row is None:
        if expected_version != 1:
            raise conflict(
                "preference_conflict",
                "Notification preferences changed since they were loaded. Reload and retry.",
            )
        # Concurrent first saves race on the primary key; the loser inserts
        # nothing and then sees the winner's row under the lock.
        await db.execute(
            pg_insert(NotificationPreference)
            .values(user_id=user_id, version=1)
            .on_conflict_do_nothing(index_elements=["user_id"])
        )
        row = await _locked_preference(db, user_id)
        if row is None:  # pragma: no cover - the insert above guarantees a row
            raise RuntimeError("notification preference row is missing")
    if row.version != expected_version:
        raise conflict(
            "preference_conflict",
            "Notification preferences changed since they were loaded. Reload and retry.",
        )
    if in_app_enabled is not None:
        row.in_app_enabled = in_app_enabled
    if email_enabled is not None:
        row.email_enabled = email_enabled
    if push_enabled is not None:
        row.push_enabled = push_enabled
    if digest_cadence is not None:
        row.digest_cadence = digest_cadence
    if digest_hour is not None:
        row.digest_hour = digest_hour
    if timezone is not None:
        row.timezone = timezone
    if push_enabled is False:
        # Turning push off suppresses the backlog too: an event that was never
        # pushed must not arrive days later when the switch is turned back on.
        await db.execute(
            update(Notification)
            .where(Notification.user_id == user_id, Notification.pushed_at.is_(None))
            .values(pushed_at=utcnow())
        )
    row.version += 1
    await db.commit()
    return preference_values(row)


async def _visible_project(db: AsyncSession, user: User, project_id: int) -> Project:
    project = await db.scalar(
        select(Project).where(
            Project.id == project_id,
            Project.deleted_at.is_(None),
            Project.id.in_(visible_project_id_select(user)),
        )
    )
    if project is None:
        raise not_found("Project")
    return project


async def _visible_task(db: AsyncSession, user: User, task_id: int) -> Task:
    task = await db.scalar(
        select(Task)
        .join(Project, Project.id == Task.project_id)
        .where(
            Task.id == task_id,
            Task.deleted_at.is_(None),
            Project.deleted_at.is_(None),
            Project.id.in_(visible_project_id_select(user)),
        )
    )
    if task is None:
        raise not_found("Task")
    return task


async def add_mute(
    db: AsyncSession,
    user: User,
    *,
    project_id: int | None = None,
    task_id: int | None = None,
) -> NotificationMute:
    """Mute one visible project or task (404 hides invisible targets)."""
    if (project_id is None) == (task_id is None):
        raise ValueError("exactly one of project_id / task_id is required")
    if project_id is not None:
        await _visible_project(db, user, project_id)
        target = ["user_id", "project_id"]
        target_where = NotificationMute.project_id.is_not(None)
    else:
        assert task_id is not None
        await _visible_task(db, user, task_id)
        target = ["user_id", "task_id"]
        target_where = NotificationMute.task_id.is_not(None)
    # ON CONFLICT makes two concurrent identical mutes one 201 + one replay,
    # never an IntegrityError.
    row_id = await db.scalar(
        pg_insert(NotificationMute)
        .values(user_id=user.id, project_id=project_id, task_id=task_id)
        .on_conflict_do_nothing(index_elements=target, index_where=target_where)
        .returning(NotificationMute.id)
    )
    row = await db.get(NotificationMute, row_id) if row_id is not None else None
    if row is None:
        row = await db.scalar(
            select(NotificationMute).where(
                NotificationMute.user_id == user.id,
                NotificationMute.project_id == project_id
                if project_id is not None
                else NotificationMute.task_id == task_id,
            )
        )
    assert row is not None
    # A mute suppresses queued mail too: stamp pending notifications of the
    # target as handled in the same transaction (unmuting does not replay).
    conditions = [Notification.user_id == user.id, Notification.emailed_at.is_(None)]
    if project_id is not None:
        conditions.append(Notification.project_id == project_id)
    if task_id is not None:
        conditions.append(Notification.task_id == task_id)
    await db.execute(update(Notification).where(*conditions).values(emailed_at=utcnow()))
    await db.commit()
    await db.refresh(row)
    return row


async def list_mutes(db: AsyncSession, user_id: int) -> list[MuteRead]:
    project = aliased(Project)
    task = aliased(Task)
    task_project = aliased(Project)
    rows = (
        await db.execute(
            select(
                NotificationMute,
                project.name,
                task.task_number,
                task.title,
                task_project.key_prefix,
            )
            .outerjoin(project, project.id == NotificationMute.project_id)
            .outerjoin(task, task.id == NotificationMute.task_id)
            .outerjoin(task_project, task_project.id == task.project_id)
            .where(NotificationMute.user_id == user_id)
            .order_by(NotificationMute.created_at, NotificationMute.id)
        )
    ).all()
    return [
        MuteRead(
            id=mute.id,
            project_id=mute.project_id,
            project_name=project_name,
            task_id=mute.task_id,
            task_key=(
                f"{key_prefix}-{task_number}"
                if task_number is not None and key_prefix is not None
                else None
            ),
            task_title=task_title,
            created_at=mute.created_at,
        )
        for mute, project_name, task_number, task_title, key_prefix in rows
    ]


async def remove_mute(db: AsyncSession, user_id: int, mute_id: int) -> None:
    row = await db.scalar(
        select(NotificationMute).where(
            NotificationMute.id == mute_id, NotificationMute.user_id == user_id
        )
    )
    if row is None:
        raise not_found("Notification mute")
    await db.delete(row)
    await db.commit()


async def issue_unsubscribe_token(
    db: AsyncSession, user_id: int, *, now: datetime | None = None
) -> str:
    """Mint a footer token for one email; only its hash is stored."""
    moment = now if now is not None else utcnow()
    token = UNSUBSCRIBE_TOKEN_PREFIX + secrets.token_urlsafe(32)
    db.add(
        NotificationUnsubscribeToken(
            user_id=user_id,
            token_hash=hash_bearer(token),
            expires_at=moment + UNSUBSCRIBE_TOKEN_TTL,
        )
    )
    await db.flush()
    return token


async def consume_unsubscribe_token(
    db: AsyncSession, token: str, *, now: datetime | None = None
) -> User | None:
    """Apply an unsubscribe link: disable optional email for its user.

    Transactional mail (password reset, invitation) is not affected -- it is
    triggered by an explicit account action, not notification routing.
    Returns the user, or None for an unknown/expired token.
    """
    moment = now if now is not None else utcnow()
    row = await db.scalar(
        select(NotificationUnsubscribeToken)
        .where(
            NotificationUnsubscribeToken.token_hash == hash_bearer(token),
            (NotificationUnsubscribeToken.expires_at.is_(None))
            | (NotificationUnsubscribeToken.expires_at > moment),
        )
        .with_for_update()
    )
    if row is None:
        return None
    user = await db.get(User, row.user_id)
    if user is None:
        return None
    await db.execute(
        pg_insert(NotificationPreference)
        .values(user_id=user.id, version=1)
        .on_conflict_do_nothing(index_elements=["user_id"])
    )
    preference = await _locked_preference(db, user.id)
    if preference is None:  # pragma: no cover - the insert above guarantees a row
        raise RuntimeError("notification preference row is missing")
    preference.email_enabled = False
    preference.digest_cadence = "off"
    preference.version += 1
    row.used_at = moment
    await db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.emailed_at.is_(None))
        .values(emailed_at=moment)
    )
    await db.commit()
    return user


async def issue_action_token(
    db: AsyncSession,
    *,
    user_id: int,
    purpose: str,
    ttl: timedelta,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    """Create a hashed single-use token; returns (plaintext, expiry)."""
    moment = now if now is not None else utcnow()
    token = ACTION_TOKEN_PREFIX + secrets.token_urlsafe(32)
    expires_at = moment + ttl
    db.add(
        EmailActionToken(
            user_id=user_id,
            purpose=purpose,
            token_hash=hash_bearer(token),
            expires_at=expires_at,
        )
    )
    await db.flush()
    return token, expires_at


async def redeem_action_token(
    db: AsyncSession,
    *,
    token: str,
    purpose: str,
    now: datetime | None = None,
) -> EmailActionToken | None:
    """Lock and validate a single-use token without consuming it yet.

    The caller performs its mutation and calls :func:`consume_action_token`
    in the same transaction, so a failed password-policy check leaves the
    link usable while a success cannot be replayed.
    """
    moment = now if now is not None else utcnow()
    return await db.scalar(
        select(EmailActionToken)
        .where(
            EmailActionToken.token_hash == hash_bearer(token),
            EmailActionToken.purpose == purpose,
            EmailActionToken.used_at.is_(None),
            EmailActionToken.expires_at > moment,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def consume_action_token(row: EmailActionToken, *, now: datetime | None = None) -> None:
    row.used_at = now if now is not None else utcnow()

"""Notification preferences, mutes and unsubscribe endpoints.

Authenticated users manage their own routing; the unsubscribe route is the
one intentionally unauthenticated endpoint (the footer token is the
credential, stored only as a SHA-256 hash). Mutating calls still pass the
normal CSRF guard, so the public page primes /auth/csrf like the login page.
"""

from __future__ import annotations

from fastapi import APIRouter, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.notifications import (
    NotificationMuteCreate,
    NotificationMuteRead,
    NotificationPreferenceRead,
    NotificationPreferenceUpdate,
    UnsubscribeCreate,
    UnsubscribeResult,
    UnsubscribeTokenRead,
)
from app.services import notification_preferences as preferences
from app.services.notifications import PreferenceValues

router = APIRouter(tags=["notifications"])


def _read(values: PreferenceValues) -> NotificationPreferenceRead:
    return NotificationPreferenceRead(
        in_app_enabled=values.in_app_enabled,
        email_enabled=values.email_enabled,
        push_enabled=values.push_enabled,
        digest_cadence=values.digest_cadence,  # type: ignore[arg-type]
        digest_hour=values.digest_hour,
        timezone=values.timezone,
        version=values.version,
    )


@router.get("/notification-preferences", response_model=NotificationPreferenceRead)
async def read_notification_preferences(
    db: DbSession, current: Caller
) -> NotificationPreferenceRead:
    """Effective routing settings (defaults when never saved)."""
    return _read(await preferences.read_preference(db, current.user.id))


@router.put("/notification-preferences", response_model=NotificationPreferenceRead)
async def update_notification_preferences(
    payload: NotificationPreferenceUpdate, db: DbSession, current: Caller
) -> NotificationPreferenceRead:
    """Versioned update; a stale expected_version is 409 preference_conflict."""
    values = await preferences.update_preference(
        db,
        current.user.id,
        expected_version=payload.expected_version,
        in_app_enabled=payload.in_app_enabled,
        email_enabled=payload.email_enabled,
        push_enabled=payload.push_enabled,
        digest_cadence=payload.digest_cadence,
        digest_hour=payload.digest_hour,
        timezone=payload.timezone,
    )
    return _read(values)


@router.get("/notification-mutes", response_model=Items[NotificationMuteRead])
async def list_notification_mutes(db: DbSession, current: Caller) -> Items[NotificationMuteRead]:
    """The caller's muted projects and tasks, oldest first."""
    rows = await preferences.list_mutes(db, current.user.id)
    return Items(
        items=[
            NotificationMuteRead(
                id=row.id,
                project_id=row.project_id,
                project_name=row.project_name,
                task_id=row.task_id,
                task_key=row.task_key,
                task_title=row.task_title,
                created_at=row.created_at,
            )
            for row in rows
        ]
    )


@router.post("/notification-mutes", response_model=NotificationMuteRead, status_code=201)
async def create_notification_mute(
    payload: NotificationMuteCreate, db: DbSession, current: Caller
) -> NotificationMuteRead:
    """Mute one visible project or task (invisible targets are 404)."""
    mute = await preferences.add_mute(
        db, current.user, project_id=payload.project_id, task_id=payload.task_id
    )
    rows = await preferences.list_mutes(db, current.user.id)
    for row in rows:
        if row.id == mute.id:
            return NotificationMuteRead(
                id=row.id,
                project_id=row.project_id,
                project_name=row.project_name,
                task_id=row.task_id,
                task_key=row.task_key,
                task_title=row.task_title,
                created_at=row.created_at,
            )
    # Unreachable: the row was just committed and is listed for its owner.
    raise RuntimeError("notification mute disappeared after creation")


@router.delete("/notification-mutes/{mute_id}", status_code=204)
async def delete_notification_mute(mute_id: int, db: DbSession, current: Caller) -> Response:
    """Remove one of the caller's mutes (someone else's is 404)."""
    await preferences.remove_mute(db, current.user.id, mute_id)
    return Response(status_code=204)


@router.post("/notification-unsubscribe-token", response_model=UnsubscribeTokenRead)
async def create_unsubscribe_token(db: DbSession, current: Caller) -> UnsubscribeTokenRead:
    """Mint a footer token for the caller (only its hash is persisted)."""
    token = await preferences.issue_unsubscribe_token(db, current.user.id)
    await db.commit()
    return UnsubscribeTokenRead(token=token)


@router.post("/notifications/unsubscribe", response_model=UnsubscribeResult)
async def unsubscribe(payload: UnsubscribeCreate, db: DbSession) -> UnsubscribeResult:
    """Disable optional notification email from a footer token (idempotent)."""
    user = await preferences.consume_unsubscribe_token(db, payload.token)
    return UnsubscribeResult(unsubscribed=user is not None)

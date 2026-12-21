"""Scheduler-driven delivery of notification email and digests.

Two scans run inside the E09 scheduler tick (no second loop, no separate
worker):

* :func:`scan_immediate_notifications` turns fresh, unemailed notifications of
  users on the ``immediate`` cadence into outbox rows;
* :func:`scan_notification_digests` enqueues one ``notification.digest`` job
  per user/cadence/period once the user's local digest hour has passed.

Both are idempotent through unique scheduler-job keys and the
``emailed_at`` stamp. Suppressed deliveries (muted project/task, opt-out,
missing address) are stamped as handled so a mute never causes an endless
re-scan; muting and unsubscribing also flush pending rows in their own
transaction. SMTP settings are read from the effective runtime snapshot, so
changing them in the admin UI takes effect on the next tick without a restart.
"""

from __future__ import annotations

import html as html_module
import logging
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import case, exists, func, literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import (
    NotificationPreference,
    SchedulerJob,
    User,
    utcnow,
)
from app.services.email import EmailSendError, enqueue_email
from app.services.email_templates import EmailTemplateError, RenderedEmail, render_email
from app.services.notification_preferences import issue_unsubscribe_token
from app.services.notifications import (
    Notification,
    PreferenceValues,
    muted_targets,
    preference_values,
    user_can_access_project,
)

logger = logging.getLogger("dispatch.notifications")

#: One immediate-email scan may enqueue this many messages.
IMMEDIATE_SCAN_LIMIT = 100

#: One digest scan may enqueue this many digest jobs.
DIGEST_SCAN_LIMIT = 50

#: Notifications older than this are not emailed (a late preference change
#: must not flood a user with weeks of backlog).
EMAIL_FRESHNESS = timedelta(days=7)

#: Digest windows.
DIGEST_WINDOW = timedelta(days=30)

#: Quiet period before a notification is eligible, so an event's own
#: transaction commits before a scan can read it.
SETTLE_DELAY = timedelta(minutes=1)


def _safe_zone(name: str) -> str:
    """The stored zone when this runtime knows it, else UTC."""
    try:
        ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError:
        return "UTC"
    return name


def _base_url(settings: Settings) -> str:
    return settings.public_base_url.strip().rstrip("/")


def _absolute(settings: Settings, path: str | None) -> str:
    base = _base_url(settings)
    if not path:
        return f"{base}/inbox"
    return f"{base}{path}"


def _unsubscribe_url(settings: Settings, token: str) -> str:
    # Fragment, not query: the bearer never reaches the server or Referer.
    return f"{_base_url(settings)}/unsubscribe#token={quote(token)}"


def _with_unsubscribe_footer(
    rendered: RenderedEmail, settings: Settings, token: str
) -> RenderedEmail:
    """Append the unsubscribe footer to both bodies (HTML escaped)."""
    url = _unsubscribe_url(settings, token)
    footer = f"\n---\nUnsubscribe from Dispatch notification email: {url}\n"
    html_footer = (
        '<hr><p style="font-size: 12px; color: #666">'
        "Unsubscribe from Dispatch notification email: "
        f'<a href="{html_module.escape(url)}">{html_module.escape(url)}</a></p>'
    )
    return RenderedEmail(
        template_key=rendered.template_key,
        template_version=rendered.template_version,
        subject=rendered.subject,
        text=rendered.text + footer,
        html=rendered.html + html_footer,
    )


#: Notification types that have an immediate-email template. 'task_update'
#: is reserved with no producer; anything else renders nothing (the scan then
#: stamps the row as handled exactly like a suppressed delivery).
EMAIL_NOTIFICATION_TYPES = frozenset(
    {
        "mention",
        "assignment",
        "comment",
        "due_soon",
        "overdue",
        "project_update",
        "approval_requested",
        "approval_decided",
    }
)


def render_notification_email(
    notification: Notification, settings: Settings, unsubscribe_token: str
) -> RenderedEmail | None:
    """Render one notification to an email, or None for an unknown type.

    Project-scoped mentions/comments (task_id null) use the project
    templates, so a status-update discussion never requires task context.
    """
    if notification.type not in EMAIL_NOTIFICATION_TYPES:
        return None
    context: dict[str, object] = dict(notification.payload or {})
    target_url = _absolute(settings, notification.url_path)
    context["task_url"] = target_url
    context["project_url"] = target_url
    context["notification_title"] = notification.title
    context["notification_body"] = notification.body or ""
    context["preferences_url"] = f"{_base_url(settings)}/settings/notifications"
    template_key = notification.type
    if notification.task_id is None and notification.type in {"mention", "comment"}:
        template_key = f"project_{notification.type}"
    rendered = render_email(template_key, context)
    return _with_unsubscribe_footer(rendered, settings, unsubscribe_token)


async def scan_immediate_notifications(
    db: AsyncSession,
    settings: Settings,
    *,
    now: datetime | None = None,
    limit: int = IMMEDIATE_SCAN_LIMIT,
) -> int:
    """Enqueue immediate-cadence notification email (returns rows processed)."""
    if not settings.email_configured:
        return 0
    moment = now if now is not None else utcnow()
    rows = (
        await db.execute(
            select(Notification, User, NotificationPreference)
            .join(User, User.id == Notification.user_id)
            .outerjoin(
                NotificationPreference,
                NotificationPreference.user_id == Notification.user_id,
            )
            .where(
                Notification.emailed_at.is_(None),
                Notification.created_at <= moment - SETTLE_DELAY,
                Notification.created_at >= moment - EMAIL_FRESHNESS,
                User.email.is_not(None),
                User.is_disabled.is_(False),
                NotificationPreference.email_enabled.is_(True),
                NotificationPreference.digest_cadence == "immediate",
            )
            .order_by(Notification.id)
            .limit(limit)
        )
    ).all()
    enqueued = 0
    for notification, user, preference_row in rows:
        preference = preference_values(preference_row)
        if not preference.email_enabled or preference.digest_cadence != "immediate":
            continue
        if notification.project_id is not None and not await user_can_access_project(
            db, user, notification.project_id
        ):
            # Membership removed since the event: suppress, don't leak titles.
            notification.emailed_at = moment
            continue
        if await muted_targets(
            db,
            user.id,
            project_id=notification.project_id,
            task_id=notification.task_id,
        ):
            # Stamp muted rows so they are not re-scanned forever; a later
            # unmute does not resurrect already-expired mail.
            notification.emailed_at = moment
            continue
        token = await issue_unsubscribe_token(db, user.id, now=moment)
        try:
            rendered = render_notification_email(notification, settings, token)
            assert user.email is not None
            row = (
                None
                if rendered is None
                else await enqueue_email(
                    db,
                    to_address=user.email,
                    rendered=rendered,
                    context={"notification_id": notification.id},
                    user_id=user.id,
                    idempotency_key=f"notification.email:{notification.id}",
                    max_attempts=settings.scheduler_max_attempts,
                    now=moment,
                )
            )
        except EmailSendError, EmailTemplateError:
            # Permanent per-message failure (bad address, retired template):
            # stamp it so it cannot wedge the scan, and log ids only.
            logger.warning(
                "notification %s not emailed (user %s): render or address failure",
                notification.id,
                user.id,
            )
        else:
            if row is not None:
                enqueued += 1
        notification.emailed_at = moment
    await db.commit()
    return enqueued


async def scan_notification_digests(
    db: AsyncSession,
    settings: Settings,
    *,
    now: datetime | None = None,
    limit: int = DIGEST_SCAN_LIMIT,
) -> int:
    """Enqueue due daily/weekly digest jobs (idempotent per user/period).

    Eligibility, the local digest hour and the exact per-period idempotency
    key are all computed in SQL. That way ``limit`` pages through users who
    actually need a job: previously it capped the first N user ids and every
    later user starved forever. Users whose job for this exact period already
    exists are excluded too, so successive ticks advance instead of
    re-selecting the same page (the scheduler owns retries; a dead-lettered
    job is requeued by an admin).
    """
    if not settings.email_configured:
        return 0
    moment = now if now is not None else utcnow()
    # A missing preference row means the documented defaults (daily, email on).
    cadence = func.coalesce(NotificationPreference.digest_cadence, "daily")
    # Stored zones are validated on write, but legacy/hand-edited rows may hold
    # an unknown name. Resolve them once here (small DISTINCT set) and build a
    # bounded CASE, so the scan never asks Postgres to interpret a bad zone.
    stored_zones = [
        zone_name
        for zone_name in (
            await db.scalars(select(NotificationPreference.timezone).distinct())
        ).all()
        if zone_name
    ]
    zone = (
        case(
            *[
                (NotificationPreference.timezone == zone_name, _safe_zone(zone_name))
                for zone_name in stored_zones
            ],
            else_="UTC",
        )
        if stored_zones
        else literal("UTC")
    )
    local_now = func.timezone(func.coalesce(zone, "UTC"), moment)
    period = case(
        (cadence == "weekly", func.to_char(local_now, 'IYYY-"W"IW')),
        else_=func.to_char(local_now, "YYYY-MM-DD"),
    )
    digest_key = func.concat("notification.digest:", User.id, ":", cadence, ":", period)
    pending = exists(
        select(1).where(
            Notification.user_id == User.id,
            Notification.emailed_at.is_(None),
            Notification.created_at <= moment - SETTLE_DELAY,
            Notification.created_at >= moment - DIGEST_WINDOW,
        )
    )
    already_scheduled = exists(select(1).where(SchedulerJob.idempotency_key == digest_key))
    eligible = (
        await db.execute(
            select(User.id, cadence, period)
            .join(NotificationPreference, NotificationPreference.user_id == User.id, isouter=True)
            .where(
                cadence.in_(("daily", "weekly")),
                func.coalesce(NotificationPreference.email_enabled, True).is_(True),
                User.email.is_not(None),
                User.is_disabled.is_(False),
                func.extract("hour", local_now)
                >= func.coalesce(NotificationPreference.digest_hour, 8),
                pending,
                ~already_scheduled,
            )
            .order_by(User.id)
            .limit(limit)
        )
    ).all()
    enqueued = 0
    for user_id, user_cadence, user_period in eligible:
        result = await db.execute(
            pg_insert(SchedulerJob)
            .values(
                kind="notification.digest",
                status="pending",
                run_at=moment,
                payload={
                    "user_id": user_id,
                    "cadence": str(user_cadence),
                    "period": str(user_period),
                },
                idempotency_key=(f"notification.digest:{user_id}:{user_cadence}:{user_period}"),
                attempts=0,
                max_attempts=settings.scheduler_max_attempts,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
        enqueued += int(getattr(result, "rowcount", 0) or 0)
    await db.commit()
    return enqueued


async def handle_digest_job(
    db: AsyncSession,
    job: SchedulerJob,
    settings: Settings | None = None,
    *,
    now: datetime | None = None,
) -> None:
    """Build and enqueue one user digest, stamping the included notifications."""
    resolved = settings if settings is not None else Settings()
    if not resolved.email_configured:
        return
    payload = dict(job.payload or {})
    raw_user_id = payload.get("user_id")
    if raw_user_id is None:
        return
    user_id = raw_user_id if isinstance(raw_user_id, int) else int(str(raw_user_id))
    cadence = str(payload.get("cadence", "daily"))
    period = str(payload.get("period", ""))
    user = await db.get(User, user_id)
    if user is None or user.is_disabled or user.email is None:
        return
    preference_row = await db.scalar(
        select(NotificationPreference)
        .where(NotificationPreference.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    preference: PreferenceValues = preference_values(preference_row)
    if not preference.email_enabled or preference.digest_cadence != cadence:
        return
    moment = now if now is not None else utcnow()
    rows = (
        await db.scalars(
            select(Notification)
            .where(
                Notification.user_id == user_id,
                Notification.emailed_at.is_(None),
                Notification.created_at <= moment - SETTLE_DELAY,
                Notification.created_at >= moment - DIGEST_WINDOW,
            )
            .order_by(Notification.created_at, Notification.id)
            .limit(200)
            .with_for_update()
        )
    ).all()
    if not rows:
        return
    deliverable: list[Notification] = []
    for row in rows:
        if row.project_id is not None and not await user_can_access_project(
            db, user, row.project_id
        ):
            row.emailed_at = moment
            continue
        if await muted_targets(db, user_id, project_id=row.project_id, task_id=row.task_id):
            row.emailed_at = moment
            continue
        deliverable.append(row)
    if not deliverable:
        return
    items = "\n".join(
        f"- {row.title}\n  {_absolute(resolved, row.url_path)}" for row in deliverable
    )
    token = await issue_unsubscribe_token(db, user_id, now=moment)
    rendered = render_email(
        "digest",
        {
            "cadence": cadence,
            "items_text": items,
            "preferences_url": f"{_base_url(resolved)}/settings/notifications",
        },
    )
    rendered = _with_unsubscribe_footer(rendered, resolved, token)
    try:
        await enqueue_email(
            db,
            to_address=user.email,
            rendered=rendered,
            context={
                "digest_user_id": user_id,
                "period": period,
                "digest_notification_ids": [row.id for row in deliverable],
            },
            user_id=user_id,
            idempotency_key=f"notification.digest.email:{user_id}:{cadence}:{period}",
            max_attempts=resolved.scheduler_max_attempts,
            now=moment,
        )
    except EmailSendError:
        logger.warning("digest for user %s not enqueued: invalid recipient address", user_id)
    for row in deliverable:
        row.emailed_at = moment
    logger.info(
        "digest enqueued user_id=%s cadence=%s period=%s notifications=%s",
        user_id,
        cadence,
        period,
        len(deliverable),
    )

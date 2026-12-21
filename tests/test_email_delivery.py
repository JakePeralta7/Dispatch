"""Email transport, templates and outbox retry semantics.

The SMTP integration test runs a real socket-level fake server and lets
``smtplib`` speak to it, so the transport path (MIME assembly, EHLO, DATA,
QUIT) is exercised end to end without a mail provider. Retry/dead-letter
tests drive the outbox state machine directly with an unreachable port.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    EmailOutbox,
    Notification,
    NotificationMute,
    NotificationPreference,
    ProjectMember,
    SchedulerJob,
    User,
)
from app.services.email import (
    EmailMessage,
    EmailSendError,
    enqueue_email,
    handle_email_job,
    scan_email_outbox,
    send_email,
)
from app.services.email_templates import (
    LATEST_VERSION,
    EmailTemplateError,
    get_template,
    render_email,
)
from tests.fake_smtp import FakeSmtp, fake_smtp_server, smtp_settings


@pytest.fixture()
def fake_smtp() -> Iterator[FakeSmtp]:
    with fake_smtp_server() as server:
        yield server


# -- templates ---------------------------------------------------------------


def test_templates_are_versioned_and_render_strictly() -> None:
    assert LATEST_VERSION["mention"] == 1
    rendered = render_email(
        "mention",
        {
            "actor_name": "Alice",
            "task_key": "DSP-1",
            "task_title": "Fix it",
            "comment_excerpt": "Can you look?",
            "task_url": "http://app.test/projects/1?task=1",
        },
    )
    assert rendered.template_key == "mention"
    assert rendered.template_version == 1
    assert "Alice mentioned you in DSP-1" in rendered.subject
    assert "Can you look?" in rendered.text
    # HTML is derived and escaped, never raw user text.
    assert "<script>" not in rendered.html
    assert get_template("mention", 1).version == 1
    with pytest.raises(EmailTemplateError):
        get_template("mention", 99)
    with pytest.raises(EmailTemplateError):
        get_template("no_such_template")
    with pytest.raises(EmailTemplateError):
        render_email("mention", {"actor_name": "Alice"})


def test_template_html_escapes_user_values() -> None:
    rendered = render_email(
        "assignment",
        {
            "actor_name": "<b>Alice</b>",
            "task_key": "DSP-1",
            "task_title": "<script>alert(1)</script>",
            "task_url": "http://app.test/projects/1?task=1",
        },
    )
    assert "&lt;b&gt;Alice&lt;/b&gt;" in rendered.html
    assert "<script>alert(1)</script>" not in rendered.html
    assert "<script>alert(1)</script>" in rendered.text


# -- SMTP transport ----------------------------------------------------------


async def test_smtp_transport_delivers_mime_message(fake_smtp: FakeSmtp) -> None:
    settings = smtp_settings(fake_smtp.port)
    await send_email(
        settings,
        EmailMessage(
            to_address="bob@example.test",
            subject="Hello Bob",
            text="Plain body",
            html="<p>Plain body</p>",
        ),
    )
    assert len(fake_smtp.messages) == 1
    raw = fake_smtp.messages[0].decode("utf-8", "replace")
    assert "Subject: Hello Bob" in raw
    assert "To: bob@example.test" in raw
    assert "From: Dispatch Test <dispatch@example.test>" in raw


async def test_smtp_configuration_errors_are_sanitized() -> None:
    settings = smtp_settings(1, smtp_host="")  # nothing listens; host empty first
    with pytest.raises(EmailSendError, match="SMTP host is not configured"):
        await send_email(settings, EmailMessage(to_address="a@b.test", subject="s", text="t"))
    # Unreachable port: only the exception type is surfaced, never addresses
    # or credentials.
    with pytest.raises(EmailSendError) as caught:
        await send_email(
            smtp_settings(1, smtp_password="super-secret-password"),
            EmailMessage(to_address="a@b.test", subject="s", text="t"),
        )
    assert "super-secret-password" not in str(caught.value)


# -- outbox ------------------------------------------------------------------


async def _user(db: AsyncSession, username: str = "outbox-user") -> User:
    user = User(
        username=username,
        display_name=username,
        email=f"{username}@example.test",
        password_hash="not-a-real-hash",
    )
    db.add(user)
    await db.commit()
    return user


async def _enqueue(db: AsyncSession, user: User, key: str, **kwargs: object) -> EmailOutbox:
    rendered = render_email("test_email", {})
    row = await enqueue_email(
        db,
        to_address=user.email or "",
        rendered=rendered,
        user_id=user.id,
        idempotency_key=key,
        **kwargs,  # type: ignore[arg-type]
    )
    await db.commit()
    assert row is not None
    return row


async def test_outbox_enqueue_is_idempotent_and_scans_once(
    db_session: AsyncSession, fake_smtp: FakeSmtp
) -> None:
    user = await _user(db_session)
    row = await _enqueue(db_session, user, "outbox-once")
    duplicate = await enqueue_email(
        db_session,
        to_address=user.email or "",
        rendered=render_email("test_email", {}),
        user_id=user.id,
        idempotency_key="outbox-once",
    )
    assert duplicate is None

    settings = smtp_settings(fake_smtp.port)
    assert await scan_email_outbox(db_session, settings) == 1
    assert await scan_email_outbox(db_session, settings) == 0
    job = await db_session.scalar(select(SchedulerJob).where(SchedulerJob.kind == "email.send"))
    assert job is not None and job.payload["outbox_id"] == row.id

    await handle_email_job(db_session, job, settings)
    await db_session.commit()
    await db_session.refresh(row)
    assert row.status == "sent" and row.sent_at is not None and row.attempts == 1
    assert len(fake_smtp.messages) == 1

    # A replay of the same job sends nothing.
    await handle_email_job(db_session, job, settings)
    await db_session.commit()
    assert len(fake_smtp.messages) == 1


async def test_outbox_failure_backs_off_then_dead_letters(db_session: AsyncSession) -> None:
    user = await _user(db_session, "retry-user")
    row = await _enqueue(db_session, user, "outbox-retry", max_attempts=1)
    settings = smtp_settings(1)  # nothing listens on port 1
    assert await scan_email_outbox(db_session, settings) == 1
    job = await db_session.scalar(select(SchedulerJob).where(SchedulerJob.kind == "email.send"))
    assert job is not None
    await handle_email_job(db_session, job, settings)
    await db_session.commit()
    await db_session.refresh(row)
    assert row.status == "dead_letter"
    assert row.attempts == 1
    assert row.last_error and "super-secret" not in row.last_error


async def test_outbox_retry_backoff_is_bounded() -> None:
    from app.services.email import _backoff

    assert _backoff(1).total_seconds() == 30
    assert _backoff(2).total_seconds() == 60
    assert _backoff(50).total_seconds() == 3600


async def test_email_disabled_scan_does_nothing(
    db_session: AsyncSession, fake_smtp: FakeSmtp
) -> None:
    user = await _user(db_session, "disabled-email-user")
    await _enqueue(db_session, user, "outbox-disabled")
    settings = smtp_settings(fake_smtp.server_address[1], email_enabled=False)
    assert await scan_email_outbox(db_session, settings) == 0


async def test_concurrent_senders_deliver_once(
    db_session: AsyncSession, session_factory, fake_smtp: FakeSmtp
) -> None:
    """A claimed/leased row is not sent twice by two concurrent handlers."""
    user = await _user(db_session, "concurrent-user")
    await _enqueue(db_session, user, "outbox-concurrent")
    settings = smtp_settings(fake_smtp.port)
    assert await scan_email_outbox(db_session, settings) == 1
    job_id = await db_session.scalar(
        select(SchedulerJob.id).where(SchedulerJob.kind == "email.send")
    )
    assert job_id is not None

    async def run() -> None:
        async with session_factory() as db:
            job = await db.get(SchedulerJob, job_id)
            assert job is not None
            await handle_email_job(db, job, settings)

    await asyncio.gather(run(), run())
    assert len(fake_smtp.messages) == 1


def test_smtp_password_is_not_in_settings_repr() -> None:
    settings = smtp_settings(587, smtp_password="super-secret-password")
    assert "super-secret-password" not in repr(settings)
    assert "super-secret-password" not in str(settings)


def test_email_logs_never_carry_the_password() -> None:
    from app.log_redaction import redact_text

    secret = "super-secret-password"
    assert secret not in redact_text(f"login failed password={secret}")
    assert secret not in redact_text(f"URL error smtp://user:{secret}@relay.test:587")


# -- project-scoped notification email (EAB-98) --------------------------------


def test_project_notifications_render_immediate_email() -> None:
    from app.config import Settings
    from app.models import Notification
    from app.services.notification_delivery import render_notification_email

    settings = Settings(public_base_url="https://dispatch.test")
    update = Notification(
        user_id=1,
        type="project_update",
        title="Alice posted a status update on Alpha",
        body="All good this week",
        url_path="/projects/1?view=overview",
        payload={"project_name": "Alpha", "actor_name": "Alice"},
    )
    rendered = render_notification_email(update, settings, "token")
    assert rendered is not None
    assert rendered.template_key == "project_update"
    assert "Alice posted a status update on Alpha" in rendered.subject
    assert "https://dispatch.test/projects/1?view=overview" in rendered.text
    assert "Unsubscribe" in rendered.text

    mention = Notification(
        user_id=1,
        type="mention",
        title="Bob mentioned you on Alpha",
        url_path="/projects/1?view=overview",
        payload={
            "actor_name": "Bob",
            "project_name": "Alpha",
            "status_update_title": "Weekly",
            "comment_excerpt": "Can you look?",
        },
    )
    rendered = render_notification_email(mention, settings, "token")
    assert rendered is not None
    assert rendered.template_key == "project_mention"
    assert "Bob mentioned you on Alpha" in rendered.subject
    assert "Can you look?" in rendered.text

    comment = Notification(
        user_id=1,
        type="comment",
        title="Bob commented on your status update",
        url_path="/projects/1?view=overview",
        payload={
            "actor_name": "Bob",
            "project_name": "Alpha",
            "status_update_title": "Weekly",
            "comment_excerpt": "Any update?",
        },
    )
    rendered = render_notification_email(comment, settings, "token")
    assert rendered is not None
    assert rendered.template_key == "project_comment"
    assert "commented on your status update" in rendered.subject

    # Task-scoped notifications keep the task templates (no regression).
    task_mention = Notification(
        user_id=1,
        task_id=5,
        type="mention",
        title="Bob mentioned you in DSP-1",
        url_path="/projects/1?task=5",
        payload={
            "actor_name": "Bob",
            "task_key": "DSP-1",
            "task_title": "Fix it",
            "comment_excerpt": "ping",
        },
    )
    rendered = render_notification_email(task_mention, settings, "token")
    assert rendered is not None
    assert rendered.template_key == "mention"
    assert "Bob mentioned you in DSP-1" in rendered.subject


def test_every_notification_type_has_an_email_decision() -> None:
    from app.services.notification_delivery import EMAIL_NOTIFICATION_TYPES
    from app.vocabularies import NOTIFICATION_TYPES

    # task_update is reserved with no producer; every other type must render
    # (a new type without a template would be silently dropped by the scan).
    assert set(NOTIFICATION_TYPES) - EMAIL_NOTIFICATION_TYPES == {"task_update"}


# -- delivery-time suppression per template (EAB-98 residual R-M-1) ------------


async def _notification_env(
    db_session: AsyncSession, template_key: str
) -> tuple[User, int, ProjectMember, EmailOutbox]:
    """A user/project/notification/outbox row for one template key."""
    from tests.api_helpers import (
        add_project_member,
        add_workspace_member,
        create_seeded_project,
        create_user,
        create_workspace,
    )

    user = await create_user(db_session, f"mail-{template_key.replace('_', '-')}")
    user.email = f"{template_key}@example.com"
    workspace = await create_workspace(db_session, name=f"Mail {template_key}")
    await add_workspace_member(db_session, workspace, user, "member")
    project, *_rest = await create_seeded_project(
        db_session, workspace, name=f"Mail {template_key}", key_prefix="MAIL"
    )
    member = await add_project_member(db_session, project, user, "member")
    notification = Notification(
        user_id=user.id,
        type="project_update" if template_key.startswith("project_") else "mention",
        project_id=project.id,
        title="Notice",
        url_path=f"/projects/{project.id}?view=overview",
    )
    db_session.add(notification)
    await db_session.flush()
    row = EmailOutbox(
        user_id=user.id,
        to_address=user.email,
        subject="Notice",
        body_text="body",
        template_key=template_key,
        template_version=1,
        context={"notification_id": notification.id},
        status="pending",
    )
    db_session.add(row)
    await db_session.commit()
    return user, project.id, member, row


@pytest.mark.parametrize(
    "template_key",
    [
        "mention",
        "project_update",
        "project_mention",
        "project_comment",
        "approval_requested",
        "approval_decided",
    ],
)
async def test_notification_templates_obey_delivery_suppression(
    db_session: AsyncSession, template_key: str
) -> None:
    """Opt-out, mute and access removal cancel mail at send time, per template.

    The scan's enqueue-time checks are a snapshot; retries/backoff widen the
    window, so the outbox re-checks routing when it actually sends.
    """
    from app.services.email import _delivery_suppressed

    user, project_id, member, row = await _notification_env(db_session, template_key)
    assert await _delivery_suppressed(db_session, row) is None

    preference = NotificationPreference(user_id=user.id, email_enabled=False)
    db_session.add(preference)
    await db_session.commit()
    assert await _delivery_suppressed(db_session, row) == "email disabled by preference"

    preference.email_enabled = True
    preference.digest_cadence = "off"
    await db_session.commit()
    assert await _delivery_suppressed(db_session, row) == "email disabled by preference"

    preference.digest_cadence = "daily"
    mute = NotificationMute(user_id=user.id, project_id=project_id)
    db_session.add(mute)
    await db_session.commit()
    assert await _delivery_suppressed(db_session, row) == "muted project or task"

    await db_session.delete(mute)
    await db_session.delete(member)
    await db_session.commit()
    assert await _delivery_suppressed(db_session, row) == "project access removed"


async def test_transactional_templates_bypass_notification_suppression(
    db_session: AsyncSession,
) -> None:
    """Password-reset mail ignores opt-out and mutes (account recovery wins)."""
    from app.services.email import _delivery_suppressed

    user, project_id, _member, row = await _notification_env(db_session, "password_reset")
    db_session.add(
        NotificationPreference(user_id=user.id, email_enabled=False, digest_cadence="off")
    )
    db_session.add(NotificationMute(user_id=user.id, project_id=project_id))
    await db_session.commit()
    assert await _delivery_suppressed(db_session, row) is None


def test_notification_template_keys_route_every_user_facing_template() -> None:
    """Drift guard: a new notification template cannot bypass suppression."""
    from app.services.email import NOTIFICATION_TEMPLATE_KEYS
    from app.services.email_templates import LATEST_VERSION

    transactional = {"test_email", "password_reset", "invitation"}
    assert set(LATEST_VERSION) - transactional == set(NOTIFICATION_TEMPLATE_KEYS)

"""Versioned, code-owned email templates.

Templates are part of the application, not the database: a release ships a
new version and the outbox keeps the rendered message plus the exact
``(template_key, template_version)`` that produced it, so retries and audits
stay reproducible even after the registry moves on. Older versions stay in
``_TEMPLATES`` until no queued message can reference them.

Rendering is strict: a missing context key is an error, never a silently
empty string. HTML bodies are derived from the plain-text body (escaped,
paragraph-wrapped), so a template author writes text once and no user value is
ever interpolated into HTML unescaped.
"""

from __future__ import annotations

import html
from dataclasses import dataclass


class EmailTemplateError(ValueError):
    """Unknown template key/version or missing rendering context."""


@dataclass(frozen=True, slots=True)
class EmailTemplate:
    """One immutable template version (plain text plus a subject line)."""

    key: str
    version: int
    subject: str
    text: str


@dataclass(frozen=True, slots=True)
class RenderedEmail:
    """A rendered message ready to enqueue."""

    template_key: str
    template_version: int
    subject: str
    text: str
    html: str


_TEMPLATES: dict[str, tuple[EmailTemplate, ...]] = {
    "test_email": (
        EmailTemplate(
            key="test_email",
            version=1,
            subject="Dispatch test email",
            text=(
                "This is a test email from Dispatch.\n\n"
                "If you can read it, the SMTP settings are working.\n"
            ),
        ),
    ),
    "mention": (
        EmailTemplate(
            key="mention",
            version=1,
            subject="{actor_name} mentioned you in {task_key}",
            text=(
                "{actor_name} mentioned you in {task_key}: {task_title}\n\n"
                "{comment_excerpt}\n\n"
                "Open the task: {task_url}\n"
            ),
        ),
    ),
    "assignment": (
        EmailTemplate(
            key="assignment",
            version=1,
            subject="{actor_name} assigned you {task_key}",
            text=(
                "{actor_name} assigned you {task_key}: {task_title}\n\nOpen the task: {task_url}\n"
            ),
        ),
    ),
    "comment": (
        EmailTemplate(
            key="comment",
            version=1,
            subject="{actor_name} commented on {task_key}",
            text=(
                "{actor_name} commented on {task_key}: {task_title}\n\n"
                "{comment_excerpt}\n\n"
                "Open the task: {task_url}\n"
            ),
        ),
    ),
    # Project-scoped variants: a status update, a mention in its discussion
    # and a comment on it carry no task, so they never require task_key or
    # task_title. notification_title/body come from the durable row.
    "project_update": (
        EmailTemplate(
            key="project_update",
            version=1,
            subject="{notification_title}",
            text=("{notification_body}\n\nOpen the project: {project_url}\n"),
        ),
    ),
    "project_mention": (
        EmailTemplate(
            key="project_mention",
            version=1,
            subject="{actor_name} mentioned you on {project_name}",
            text=(
                "{actor_name} mentioned you on {project_name}: "
                "{status_update_title}\n\n"
                "{comment_excerpt}\n\n"
                "Open the project: {project_url}\n"
            ),
        ),
    ),
    "project_comment": (
        EmailTemplate(
            key="project_comment",
            version=1,
            subject="{actor_name} commented on your status update in {project_name}",
            text=(
                "{actor_name} commented on your status update "
                "in {project_name}: {status_update_title}\n\n"
                "{comment_excerpt}\n\n"
                "Open the project: {project_url}\n"
            ),
        ),
    ),
    "due_soon": (
        EmailTemplate(
            key="due_soon",
            version=1,
            subject="Due soon: {task_key} is due {due_date}",
            text=(
                "{task_key} is due on {due_date}.\n\n{task_title}\n\nOpen the task: {task_url}\n"
            ),
        ),
    ),
    "overdue": (
        EmailTemplate(
            key="overdue",
            version=1,
            subject="Overdue: {task_key} was due {due_date}",
            text=(
                "{task_key} was due on {due_date} and is still open.\n\n"
                "{task_title}\n\n"
                "Open the task: {task_url}\n"
            ),
        ),
    ),
    "approval_requested": (
        EmailTemplate(
            key="approval_requested",
            version=1,
            subject="{actor_name} requested your approval on {task_key}",
            text=(
                "You have a pending approval on {task_key}: {task_title}\n\n"
                "Open the task: {task_url}\n"
            ),
        ),
    ),
    "approval_decided": (
        EmailTemplate(
            key="approval_decided",
            version=1,
            subject="{actor_name} decided the approval on {task_key}",
            text=(
                "The approval on {task_key} is now {approval_state}: {task_title}\n\n"
                "Open the task: {task_url}\n"
            ),
        ),
    ),
    "digest": (
        EmailTemplate(
            key="digest",
            version=1,
            subject="Your {cadence} Dispatch digest",
            text=(
                "Here is what happened since your last digest:\n\n"
                "{items_text}\n"
                "Manage what you receive: {preferences_url}\n"
            ),
        ),
    ),
    "password_reset": (
        EmailTemplate(
            key="password_reset",
            version=1,
            subject="Reset your Dispatch password",
            text=(
                "Someone requested a password reset for your Dispatch account.\n\n"
                "Set a new password: {reset_url}\n\n"
                "The link expires at {expires_at}. If you did not request this, "
                "ignore this email; your password is unchanged.\n"
            ),
        ),
    ),
    "invitation": (
        EmailTemplate(
            key="invitation",
            version=1,
            subject="You are invited to Dispatch",
            text=(
                "An administrator invited you to Dispatch.\n\n"
                "Accept the invitation and choose a password: {invitation_url}\n\n"
                "The link expires at {expires_at}.\n"
            ),
        ),
    ),
}

#: Latest version per key -- what new messages use.
LATEST_VERSION: dict[str, int] = {
    key: max(template.version for template in versions) for key, versions in _TEMPLATES.items()
}


class _StrictContext(dict[str, str]):
    """``format_map`` mapping that rejects a missing placeholder loudly."""

    def __missing__(self, key: str) -> str:
        raise EmailTemplateError(f"missing email template context value: {key}")


def get_template(key: str, version: int | None = None) -> EmailTemplate:
    """Return the requested template version (latest when omitted)."""
    versions = _TEMPLATES.get(key)
    if not versions:
        raise EmailTemplateError(f"unknown email template: {key}")
    wanted = LATEST_VERSION[key] if version is None else version
    for template in versions:
        if template.version == wanted:
            return template
    raise EmailTemplateError(f"unknown version {wanted} for email template: {key}")


def _html_from_text(text: str) -> str:
    """Escape and paragraph-wrap a plain-text body (never raw user HTML)."""
    paragraphs = [paragraph for paragraph in text.split("\n\n") if paragraph.strip()]
    rendered = "".join(
        f"<p>{html.escape(paragraph).replace(chr(10), '<br>')}</p>" for paragraph in paragraphs
    )
    return f'<div style="font-family: sans-serif; line-height: 1.5">{rendered}</div>'


def render_email(
    key: str, context: dict[str, object], *, version: int | None = None
) -> RenderedEmail:
    """Render one template version with strict context and escaped HTML."""
    template = get_template(key, version)
    values = _StrictContext(
        {name: "" if value is None else str(value) for name, value in context.items()}
    )
    subject = template.subject.format_map(values)
    text = template.text.format_map(values)
    return RenderedEmail(
        template_key=template.key,
        template_version=template.version,
        subject=subject[:500],
        text=text,
        html=_html_from_text(text),
    )

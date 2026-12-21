"""Form/intake service: builder CRUD, public capability links and submissions.

Forms are project configuration (admin+ to write, viewer+ to read); the
public half is a capability URL whose plaintext token is never stored --
only its SHA-256 is, and it is returned once on create/regenerate. Public
reads are deliberately sanitized: no project id/name, members, defaults or
task data ever cross that boundary, and any inactive/expired/revoked/
exhausted token is a plain 404 (project-private semantics).

A submission validates answers against the live builder document, creates
the task through the task engine in the same transaction, stores the
submission history row, applies default tags, attaches uploaded files and
records a ``form.submitted`` activity event. Honeypot hits are stored as
spam submissions and answered with the ordinary confirmation; a small
in-process throttle bounds attempts per form and source address.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import io
import json
import re
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, BinaryIO, cast
from urllib.parse import urlsplit

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.errors import AppError, conflict, not_found, validation_error
from app.models import (
    ActivityEvent as ActivityEventRow,
)
from app.models import (
    Attachment,
    CustomField,
    Form,
    FormField,
    FormSubmission,
    Project,
    ProjectMember,
    Tag,
    Task,
    TaskTag,
    User,
    WorkspaceMember,
    utcnow,
)
from app.ordering import initial_key, key_between
from app.schemas.common import Items
from app.schemas.custom_fields import CustomFieldValueInput
from app.schemas.forms import (
    FormAnswerInput,
    FormAttachmentInput,
    FormCreate,
    FormCreated,
    FormFieldInput,
    FormFieldRead,
    FormPatch,
    FormRead,
    FormSubmissionRead,
    FormSubmit,
    FormTokenRead,
    PublicFormField,
    PublicFormRead,
    PublicFormSubmitRead,
)
from app.schemas.tasks import TaskCreate
from app.services.authz import (
    GUEST_ROLE,
    effective_project_role,
    get_project,
    has_role,
    require_project_role,
    workspace_role_for,
)
from app.services.custom_fields import EnabledField, enabled_fields, field_options, parse_value
from app.services.notifications import create_notification, user_can_access_project
from app.services.tasks import create_task_in_transaction, publish_activity_row
from app.storage import (
    FileTooLargeError,
    StorageBackend,
    sanitize_filename,
    sniff_content_type,
)
from app.vocabularies import TASK_PRIORITIES, CustomFieldType

#: Public capability tokens are URL-safe and unguessable; the stored hash is
#: the only server-side form of the token.
TOKEN_BYTES = 32
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{20,200}$")
PUBLIC_PATH_TEMPLATE = "/forms/{token}"
#: The hidden field a bot fills in; humans never see it.
HONEYPOT_FIELD = "website"
#: Per form + source address attempt budget inside one window.
DEFAULT_RATE_LIMIT = 10
DEFAULT_RATE_WINDOW_SECONDS = 300.0
DEFAULT_RATE_MAX_KEYS = 2048
#: Attachments and answer bounds for one intake request.
MAX_SUBMISSION_FILES = 5
MAX_ANSWER_BYTES = 64 * 1024
MAX_VALUES_JSON_BYTES = 256 * 1024
DEFAULT_CONFIRMATION = "Thanks! Your request was received."
#: Public reads update last-used at most once per window (one write a minute
#: per live link, not one per anonymous request).
PUBLIC_TOKEN_TOUCH_SECONDS = 60


def sha256_hex(value: str) -> str:
    """Hex SHA-256 used for capability tokens and client-address hashes."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_public_token() -> tuple[str, str, str]:
    """Mint (plaintext, stored hash, display prefix) for one public link."""
    plaintext = secrets.token_urlsafe(TOKEN_BYTES)
    return plaintext, sha256_hex(plaintext), plaintext[:8]


def public_path(token: str) -> str:
    """SPA path a submitter opens for *token*."""
    return PUBLIC_PATH_TEMPLATE.format(token=token)


class FormSubmissionThrottle:
    """Bounded sliding-window limiter keyed by form and source address.

    Single-process state like the login throttle (the deployment is
    single-replica). A restart clears it, which is acceptable: the limit is a
    spam speed bump on top of the honeypot, not the only barrier.
    """

    def __init__(
        self,
        *,
        now: Callable[[], float] = time.monotonic,
        limit: int = DEFAULT_RATE_LIMIT,
        window_seconds: float = DEFAULT_RATE_WINDOW_SECONDS,
        max_keys: int = DEFAULT_RATE_MAX_KEYS,
    ) -> None:
        self._now = now
        self.limit = limit
        self.window_seconds = window_seconds
        self._max_keys = max_keys
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def tracked_count(self) -> int:
        with self._lock:
            return len(self._hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()

    def allow(self, key: str) -> bool:
        """Record one attempt; False when the key is over its window budget."""
        with self._lock:
            now = self._now()
            if key not in self._hits and len(self._hits) >= self._max_keys:
                # Bounded memory: expired keys go first, then the oldest live
                # key is evicted (its next attempt starts a fresh window).
                self._prune(now)
                while len(self._hits) >= self._max_keys:
                    self._hits.pop(next(iter(self._hits)))
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self.window_seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True

    def _prune(self, now: float) -> None:
        for key in list(self._hits):
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window_seconds:
                hits.popleft()
            if not hits:
                del self._hits[key]


@dataclass(frozen=True, slots=True)
class FormUpload:
    """One uploaded file handed to the service (the API adapts UploadFile)."""

    filename: str
    content_type: str | None
    fileobj: BinaryIO


@dataclass(slots=True)
class _AnswerPlan:
    title: str
    description: str | None
    custom_field_values: list[CustomFieldValueInput] = field(default_factory=list)
    stored: dict[str, object] = field(default_factory=dict)


# --- lookups and readers ------------------------------------------------------


async def _scoped_form(
    db: AsyncSession, user: User, project_id: int, form_id: int, minimum: str
) -> tuple[Project, Form]:
    project, _role = await require_project_role(db, user, project_id, minimum)
    form = await db.scalar(select(Form).where(Form.id == form_id, Form.project_id == project.id))
    if form is None:
        raise not_found("Form")
    return project, form


async def _field_rows(db: AsyncSession, form_id: int) -> list[tuple[FormField, CustomField | None]]:
    rows = await db.execute(
        select(FormField, CustomField)
        .outerjoin(CustomField, CustomField.id == FormField.custom_field_id)
        .where(FormField.form_id == form_id)
        .order_by(FormField.position_key, FormField.id)
    )
    return [(field, definition) for field, definition in rows.all()]


def _field_read(field: FormField, definition: CustomField | None) -> FormFieldRead:
    return FormFieldRead(
        id=field.id,
        kind=cast(Any, field.kind),
        custom_field_id=field.custom_field_id,
        label=field.label,
        help_text=field.help_text,
        is_required=field.is_required,
        position_key=field.position_key,
        field_type=cast(CustomFieldType, definition.field_type) if definition else None,
        options=field_options(definition) if definition else [],
    )


def _form_read(form: Form, rows: list[tuple[FormField, CustomField | None]]) -> FormRead:
    return FormRead(
        id=form.id,
        project_id=form.project_id,
        name=form.name,
        description=form.description,
        is_active=form.is_active,
        has_public_token=form.public_token_hash is not None,
        public_token_prefix=form.public_token_prefix,
        token_created_at=form.token_created_at,
        public_token_last_used_at=form.public_token_last_used_at,
        expires_at=form.expires_at,
        submission_limit=form.submission_limit,
        submission_count=form.submission_count,
        confirmation_message=form.confirmation_message,
        redirect_url=form.redirect_url,
        default_title=form.default_title,
        default_description=form.default_description,
        default_priority=cast(Any, form.default_priority),
        default_assignee_id=form.default_assignee_id,
        default_tag_ids=[int(tag_id) for tag_id in (form.default_tag_ids or [])],
        default_due_days=form.default_due_days,
        fields=[_field_read(field, definition) for field, definition in rows],
        created_by_id=form.created_by_id,
        created_at=form.created_at,
        updated_at=form.updated_at,
    )


async def _lock_form(db: AsyncSession, form_id: int) -> Form:
    """Fresh row under FOR UPDATE (token lifecycle serialisation)."""
    form = await db.scalar(
        select(Form)
        .where(Form.id == form_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if form is None:  # pragma: no cover - the scoped read just found it
        raise not_found("Form")
    return form


async def _read_form(db: AsyncSession, form: Form) -> FormRead:
    return _form_read(form, await _field_rows(db, form.id))


def _form_not_accepting() -> AppError:
    return conflict("form_not_accepting", "This form is not accepting submissions.")


def _is_open(form: Form, project: Project) -> bool:
    if not form.is_active or project.is_archived:
        return False
    if form.expires_at is not None and form.expires_at <= utcnow():
        return False
    if form.submission_limit is not None and form.submission_count >= form.submission_limit:
        return False
    return True


def _closed_error(*, public: bool) -> AppError:
    # Public callers cannot distinguish unknown, revoked, expired, inactive
    # and exhausted tokens: every one is the same 404.
    return not_found("Form") if public else _form_not_accepting()


async def _form_by_token(
    db: AsyncSession, token: str, *, lock: bool = False
) -> tuple[Form, Project]:
    if not TOKEN_PATTERN.fullmatch(token):
        raise not_found("Form")
    statement = select(Form).where(Form.public_token_hash == sha256_hex(token))
    if lock:
        statement = statement.with_for_update()
    form = await db.scalar(statement)
    if form is None:
        raise not_found("Form")
    # get_project is the liveness check: it also rejects a soft-deleted
    # project or workspace, so a capability link dies with its container.
    project = await get_project(db, form.project_id)
    if project is None:
        raise not_found("Form")
    return form, project


async def _touch_public_token(db: AsyncSession, form: Form) -> None:
    """Record a successful public read, coalesced to one write per minute.

    A direct conditional UPDATE (not a row lock) keeps concurrent anonymous
    reads from serializing; only the first read in the window matches.
    """
    now = utcnow()
    cutoff = now - timedelta(seconds=PUBLIC_TOKEN_TOUCH_SECONDS)
    result = await db.execute(
        update(Form)
        .where(
            Form.id == form.id,
            Form.public_token_hash == form.public_token_hash,
            or_(
                Form.public_token_last_used_at.is_(None),
                Form.public_token_last_used_at < cutoff,
            ),
        )
        .values(public_token_last_used_at=now)
    )
    await db.commit()
    if getattr(result, "rowcount", 0):
        form.public_token_last_used_at = now


# --- builder validation ------------------------------------------------------


async def _enabled_map(db: AsyncSession, project_id: int) -> dict[int, EnabledField]:
    return {entry.field.id: entry for entry in await enabled_fields(db, project_id)}


async def _validate_field_specs(
    db: AsyncSession, project: Project, specs: Sequence[FormFieldInput]
) -> list[tuple[FormFieldInput, CustomField | None, str]]:
    """Validate builder fields against the project's live enabled fields."""
    enabled = await _enabled_map(db, project.id)
    seen_custom: set[int] = set()
    title_count = 0
    description_count = 0
    resolved: list[tuple[FormFieldInput, CustomField | None, str]] = []
    for spec in specs:
        if spec.kind == "custom_field":
            assert spec.custom_field_id is not None  # schema validator guarantees it
            entry = enabled.get(spec.custom_field_id)
            if entry is None:
                raise validation_error(
                    "unknown_custom_field",
                    "That custom field is not enabled in this project.",
                    "fields",
                    f"Field {spec.custom_field_id} is not enabled in this project.",
                )
            if entry.field.is_archived:
                raise validation_error(
                    "field_archived",
                    "That custom field is archived.",
                    "fields",
                    "Unarchive it in the workspace library first.",
                )
            if entry.field.id in seen_custom:
                raise validation_error(
                    "duplicate_custom_field",
                    "A custom field can appear only once on a form.",
                    "fields",
                    f"Field {entry.field.name!r} is duplicated.",
                )
            seen_custom.add(entry.field.id)
            resolved.append((spec, entry.field, spec.label or entry.field.name))
            continue
        if spec.kind == "title":
            title_count += 1
            if title_count > 1:
                raise validation_error(
                    "duplicate_builtin_field",
                    "A form can have at most one title question.",
                    "fields",
                    "Remove the duplicate title question.",
                )
            resolved.append((spec, None, spec.label or "Title"))
        else:
            description_count += 1
            if description_count > 1:
                raise validation_error(
                    "duplicate_builtin_field",
                    "A form can have at most one description question.",
                    "fields",
                    "Remove the duplicate description question.",
                )
            resolved.append((spec, None, spec.label or "Description"))
    missing_required = [
        entry.field.name
        for entry in enabled.values()
        if entry.setting.is_required and entry.field.id not in seen_custom
    ]
    if missing_required:
        # A required project field that the form cannot collect would make
        # every submission fail at the task layer; refuse the builder change
        # with the field names (this caller is an authenticated admin).
        raise validation_error(
            "required_custom_field_missing",
            "Every required project field must be included on the form.",
            "fields",
            f"Required project fields missing: {missing_required}.",
        )
    if not resolved:
        raise validation_error(
            "empty_form", "A form needs at least one field.", "fields", "Add a question."
        )
    return resolved


def _position_keys(count: int) -> list[str]:
    keys: list[str] = []
    previous: str | None = None
    for _ in range(count):
        key = initial_key() if previous is None else key_between(previous, None)
        keys.append(key)
        previous = key
    return keys


async def _validate_defaults(
    db: AsyncSession,
    project: Project,
    *,
    priority: str,
    assignee_id: int | None,
    tag_ids: Sequence[int],
    due_days: int | None,
    redirect_url: str | None,
) -> None:
    if priority not in TASK_PRIORITIES:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "default_priority",
            "Unknown priority.",
        )
    if assignee_id is not None:
        assignee = await db.get(User, assignee_id)
        if (
            assignee is None
            or assignee.is_disabled
            or await effective_project_role(db, assignee, project) is None
        ):
            raise validation_error(
                "not_project_member",
                "The default assignee does not have access to this project.",
                "default_assignee_id",
                "Choose an active project member.",
            )
    unique_tags = list(dict.fromkeys(int(tag_id) for tag_id in tag_ids))
    if unique_tags:
        found = set(
            (
                await db.scalars(
                    select(Tag.id).where(
                        Tag.id.in_(unique_tags), Tag.workspace_id == project.workspace_id
                    )
                )
            ).all()
        )
        missing = [tag_id for tag_id in unique_tags if tag_id not in found]
        if missing:
            raise validation_error(
                "unknown_tag",
                "A default tag does not exist in this workspace.",
                "default_tag_ids",
                f"Unknown tag ids: {missing}.",
            )
    if due_days is not None and not 0 <= due_days <= 3650:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "default_due_days",
            "Use 0-3650 days.",
        )
    if redirect_url is not None:
        parts = urlsplit(redirect_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise validation_error(
                "invalid_redirect_url",
                "The redirect URL must be an absolute http(s) URL.",
                "redirect_url",
                "Use a URL such as https://example.com/thanks.",
            )


async def _record_form_activity(
    db: AsyncSession,
    project: Project,
    form: Form,
    user: User,
    verb: str,
    changes: dict[str, object] | None,
) -> ActivityEventRow:
    return await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=None,
        actor_id=user.id,
        verb=verb,
        changes=changes,
    )


# --- builder CRUD ------------------------------------------------------------


async def list_forms(db: AsyncSession, user: User, project_id: int) -> Items[FormRead]:
    """List a project's forms in creation order (project viewer+)."""
    project, _role = await require_project_role(db, user, project_id, "viewer")
    forms = (
        await db.scalars(select(Form).where(Form.project_id == project.id).order_by(Form.id))
    ).all()
    items = [await _read_form(db, form) for form in forms]
    return Items(items=items)


async def get_form(db: AsyncSession, user: User, project_id: int, form_id: int) -> FormRead:
    """Read one form with its ordered fields (project viewer+)."""
    _project, form = await _scoped_form(db, user, project_id, form_id, "viewer")
    return await _read_form(db, form)


async def create_form(
    db: AsyncSession, user: User, project_id: int, payload: FormCreate
) -> FormCreated:
    """Create a form and mint its first public token (project admin+)."""
    project, _role = await require_project_role(db, user, project_id, "admin")
    specs = await _validate_field_specs(db, project, payload.fields)
    await _validate_defaults(
        db,
        project,
        priority=payload.default_priority,
        assignee_id=payload.default_assignee_id,
        tag_ids=payload.default_tag_ids,
        due_days=payload.default_due_days,
        redirect_url=payload.redirect_url,
    )
    token, token_hash, prefix = new_public_token()
    form = Form(
        project_id=project.id,
        name=payload.name,
        description=payload.description,
        is_active=payload.is_active,
        public_token_hash=token_hash,
        public_token_prefix=prefix,
        token_created_at=utcnow(),
        expires_at=payload.expires_at,
        submission_limit=payload.submission_limit,
        submission_count=0,
        confirmation_message=payload.confirmation_message,
        redirect_url=payload.redirect_url,
        default_title=payload.default_title,
        default_description=payload.default_description,
        default_priority=payload.default_priority,
        default_assignee_id=payload.default_assignee_id,
        default_tag_ids=list(dict.fromkeys(payload.default_tag_ids)),
        default_due_days=payload.default_due_days,
        created_by_id=user.id,
    )
    db.add(form)
    await db.flush()
    keys = _position_keys(len(specs))
    for index, (spec, definition, label) in enumerate(specs):
        db.add(
            FormField(
                form_id=form.id,
                kind=spec.kind,
                custom_field_id=definition.id if definition else None,
                label=label,
                help_text=spec.help_text,
                is_required=spec.is_required,
                position_key=keys[index],
            )
        )
    activity = await _record_form_activity(
        db, project, form, user, "form.created", {"form_id": form.id, "name": form.name}
    )
    await db.commit()
    await publish_activity_row(db, activity)
    read = await _read_form(db, form)
    return FormCreated(**read.model_dump(), public_token=token, public_path=public_path(token))


async def _apply_field_specs(
    db: AsyncSession,
    form: Form,
    specs: Sequence[tuple[FormFieldInput, CustomField | None, str]],
) -> None:
    existing = {field.id: field for field, _definition in await _field_rows(db, form.id)}
    kept_ids = {spec.id for spec, _definition, _label in specs if spec.id is not None}
    for field_id, row in existing.items():
        if field_id not in kept_ids:
            await db.delete(row)
    await db.flush()
    keys = _position_keys(len(specs))
    for index, (spec, definition, label) in enumerate(specs):
        if spec.id is None:
            db.add(
                FormField(
                    form_id=form.id,
                    kind=spec.kind,
                    custom_field_id=definition.id if definition else None,
                    label=label,
                    help_text=spec.help_text,
                    is_required=spec.is_required,
                    position_key=keys[index],
                )
            )
            continue
        existing_row = existing.get(spec.id)
        if existing_row is None:
            raise validation_error(
                "unknown_form_field",
                "That field does not belong to this form.",
                "fields",
                f"Field id {spec.id} is not part of this form.",
            )
        target_custom = definition.id if definition else None
        if existing_row.kind != spec.kind or existing_row.custom_field_id != target_custom:
            # Swapping kinds/sources between rows can trip the partial unique
            # indexes mid-update (a 500); require delete + re-add instead.
            raise validation_error(
                "invalid_form_field_change",
                "A field's kind or custom field cannot be changed.",
                "fields",
                f"Remove field {spec.id} and add a new one instead.",
            )
        existing_row.kind = spec.kind
        existing_row.custom_field_id = target_custom
        existing_row.label = label
        existing_row.help_text = spec.help_text
        existing_row.is_required = spec.is_required
        existing_row.position_key = keys[index]
    await db.flush()


async def update_form(
    db: AsyncSession, user: User, project_id: int, form_id: int, payload: FormPatch
) -> FormRead:
    """Patch a form; ``fields`` replaces the ordered builder list (admin+)."""
    project, form = await _scoped_form(db, user, project_id, form_id, "admin")
    data = payload.model_dump(exclude_unset=True, exclude={"fields"})
    resolved_fields: list[tuple[FormFieldInput, CustomField | None, str]] | None = None
    if "fields" in payload.model_fields_set:
        if payload.fields is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                "fields",
                "A form needs at least one field.",
            )
        resolved_fields = await _validate_field_specs(db, project, payload.fields)

    for required_name in ("name", "is_active", "default_priority", "default_tag_ids"):
        if required_name in data and data[required_name] is None:
            raise validation_error(
                "validation_error",
                "Request validation failed.",
                required_name,
                "Input should not be null.",
            )

    changed: list[str] = []
    scalar_fields = (
        "name",
        "description",
        "is_active",
        "expires_at",
        "submission_limit",
        "confirmation_message",
        "redirect_url",
        "default_title",
        "default_description",
        "default_priority",
        "default_assignee_id",
        "default_tag_ids",
        "default_due_days",
    )
    for name in scalar_fields:
        if name not in data:
            continue
        old = getattr(form, name)
        new = data[name]
        if old == new:
            continue
        setattr(form, name, new)
        changed.append(name)
    if "confirmation_message" in changed and form.confirmation_message is None:
        form.confirmation_message = DEFAULT_CONFIRMATION
    if "default_tag_ids" in changed:
        form.default_tag_ids = list(dict.fromkeys(form.default_tag_ids or []))

    await _validate_defaults(
        db,
        project,
        priority=form.default_priority,
        assignee_id=form.default_assignee_id,
        tag_ids=form.default_tag_ids or [],
        due_days=form.default_due_days,
        redirect_url=form.redirect_url,
    )
    if resolved_fields is not None:
        await _apply_field_specs(db, form, resolved_fields)
        changed.append("fields")
    activity = None
    if changed:
        activity = await _record_form_activity(
            db, project, form, user, "form.updated", {"form_id": form.id, "changed": changed}
        )
    await db.commit()
    if activity is not None:
        await publish_activity_row(db, activity)
    return await _read_form(db, form)


async def delete_form(db: AsyncSession, user: User, project_id: int, form_id: int) -> None:
    """Delete a form and its submissions (project admin+)."""
    project, form = await _scoped_form(db, user, project_id, form_id, "admin")
    activity = await _record_form_activity(
        db, project, form, user, "form.deleted", {"form_id": form.id, "name": form.name}
    )
    await db.delete(form)
    await db.commit()
    await publish_activity_row(db, activity)


async def regenerate_token(
    db: AsyncSession, user: User, project_id: int, form_id: int
) -> FormTokenRead:
    """Replace the public token; the old link stops working immediately."""
    project, form = await _scoped_form(db, user, project_id, form_id, "admin")
    form = await _lock_form(db, form.id)
    token, token_hash, prefix = new_public_token()
    form.public_token_hash = token_hash
    form.public_token_prefix = prefix
    form.token_created_at = utcnow()
    activity = await _record_form_activity(
        db, project, form, user, "form.token_regenerated", {"form_id": form.id}
    )
    await db.commit()
    await publish_activity_row(db, activity)
    return FormTokenRead(
        public_token=token,
        public_path=public_path(token),
        token_prefix=prefix,
        token_created_at=form.token_created_at,
    )


async def revoke_token(db: AsyncSession, user: User, project_id: int, form_id: int) -> None:
    """Revoke the public token (idempotent); the link becomes a 404."""
    project, form = await _scoped_form(db, user, project_id, form_id, "admin")
    form = await _lock_form(db, form.id)
    if form.public_token_hash is None:
        return
    form.public_token_hash = None
    form.public_token_prefix = None
    form.token_created_at = None
    activity = await _record_form_activity(
        db, project, form, user, "form.token_revoked", {"form_id": form.id}
    )
    await db.commit()
    await publish_activity_row(db, activity)


# --- submissions -------------------------------------------------------------


async def _task_keys(db: AsyncSession, project: Project, task_ids: Sequence[int]) -> dict[int, str]:
    if not task_ids:
        return {}
    rows = await db.execute(select(Task.id, Task.task_number).where(Task.id.in_(task_ids)))
    return {task_id: f"{project.key_prefix}-{number}" for task_id, number in rows.all()}


def _submission_read(
    row: FormSubmission, project: Project, task_keys: dict[int, str]
) -> FormSubmissionRead:
    return FormSubmissionRead(
        id=row.id,
        form_id=row.form_id,
        task_id=row.task_id,
        task_key=task_keys.get(row.task_id) if row.task_id is not None else None,
        source=cast(Any, row.source),
        status=cast(Any, row.status),
        values=dict(row.values or {}),
        submitted_by_id=row.submitted_by_id,
        created_at=row.created_at,
    )


async def _submissions_page(
    db: AsyncSession,
    project: Project,
    form: Form,
    *,
    limit: int,
    offset: int,
) -> Items[FormSubmissionRead]:
    rows = (
        await db.scalars(
            select(FormSubmission)
            .where(FormSubmission.form_id == form.id)
            .order_by(FormSubmission.id.desc())
            .limit(min(max(limit, 1), 200))
            .offset(max(offset, 0))
        )
    ).all()
    keys = await _task_keys(db, project, [row.task_id for row in rows if row.task_id is not None])
    return Items(items=[_submission_read(row, project, keys) for row in rows])


async def _deny_guest_submission_reader(db: AsyncSession, user: User, project: Project) -> None:
    """Submission history is member+ for guests (E19 review L15).

    A read-only guest may see a project's tasks, but intake submissions carry
    free-text answers and sometimes submitter contact data: the external
    read-only grant does not extend to them. Normal workspace viewers keep
    their existing access.
    """
    if await workspace_role_for(db, user, project.workspace_id) == GUEST_ROLE:
        raise AppError("forbidden", "Insufficient role.", 403)


async def list_submissions(
    db: AsyncSession,
    user: User,
    project_id: int,
    form_id: int,
    *,
    limit: int = 50,
    offset: int = 0,
) -> Items[FormSubmissionRead]:
    """Submission history, newest first (project viewer+, never guests)."""
    project, form = await _scoped_form(db, user, project_id, form_id, "viewer")
    await _deny_guest_submission_reader(db, user, project)
    return await _submissions_page(db, project, form, limit=limit, offset=offset)


async def get_submission(
    db: AsyncSession, user: User, project_id: int, form_id: int, submission_id: int
) -> FormSubmissionRead:
    """One submission with its created-task link (project viewer+, never guests)."""
    project, form = await _scoped_form(db, user, project_id, form_id, "viewer")
    await _deny_guest_submission_reader(db, user, project)
    row = await db.scalar(
        select(FormSubmission).where(
            FormSubmission.id == submission_id, FormSubmission.form_id == form.id
        )
    )
    if row is None:
        raise not_found("Form submission")
    keys = await _task_keys(db, project, [row.task_id] if row.task_id is not None else [])
    return _submission_read(row, project, keys)


async def _submission_actor(
    db: AsyncSession, form: Form, project: Project, *, public: bool = False
) -> User:
    """A live member to execute the intake task (public has no user).

    The capability is the form, not any one person's role: the creator is
    preferred only while they still hold member+, then project owners/admins,
    workspace owners/admins and instance admins. The chosen executor is used
    solely for the fixed task-create path (mapped fields, defaults and
    attachments), never for arbitrary caller-chosen operations. A form whose
    whole team is gone fails closed.
    """
    candidate_ids: list[int] = []
    if form.created_by_id is not None:
        candidate_ids.append(form.created_by_id)
    project_rows = await db.scalars(
        select(ProjectMember.user_id)
        .where(
            ProjectMember.project_id == project.id,
            ProjectMember.role.in_(("owner", "admin")),
        )
        .order_by(ProjectMember.role.desc(), ProjectMember.user_id)
    )
    candidate_ids.extend(int(user_id) for user_id in project_rows.all())
    workspace_rows = await db.scalars(
        select(WorkspaceMember.user_id)
        .where(
            WorkspaceMember.workspace_id == project.workspace_id,
            WorkspaceMember.role.in_(("owner", "admin")),
        )
        .order_by(WorkspaceMember.role.desc(), WorkspaceMember.user_id)
    )
    candidate_ids.extend(int(user_id) for user_id in workspace_rows.all())
    admin_rows = await db.scalars(
        select(User.id)
        .where(User.is_instance_admin.is_(True), User.is_disabled.is_(False))
        .order_by(User.id)
    )
    candidate_ids.extend(int(user_id) for user_id in admin_rows.all())
    seen: set[int] = set()
    for user_id in candidate_ids:
        if user_id in seen:
            continue
        seen.add(user_id)
        user = await db.get(User, user_id)
        if user is None or user.is_disabled:
            continue
        role = await effective_project_role(db, user, project)
        if has_role(role, "member"):
            return user
    raise conflict(
        "form_owner_unavailable",
        "This form is temporarily unavailable."
        if public
        else "The form's owning team no longer has access to this project.",
    )


def _lexical_from_text(text: str) -> dict[str, object]:
    """Minimal Lexical document for a plain-text answer (editor-compatible)."""
    lines = text.splitlines() or [""]
    children = [
        {
            "children": [
                {
                    "detail": 0,
                    "format": 0,
                    "mode": "normal",
                    "style": "",
                    "text": line,
                    "type": "text",
                    "version": 1,
                }
            ],
            "direction": None,
            "format": "",
            "indent": 0,
            "type": "paragraph",
            "version": 1,
        }
        for line in lines
    ]
    return {
        "root": {
            "children": children,
            "direction": None,
            "format": "",
            "indent": 0,
            "type": "root",
            "version": 1,
        }
    }


def _invalid_answer(field_id: int, detail: str, code: str = "invalid_answer") -> AppError:
    return validation_error(code, "Invalid form answer.", f"values.{field_id}", detail)


async def _plan_answers(
    db: AsyncSession,
    form: Form,
    project: Project,
    answers: Sequence[FormAnswerInput],
) -> _AnswerPlan:
    """Validate answers against the live builder document into a task plan."""
    fields = await _field_rows(db, form.id)
    enabled = await _enabled_map(db, project.id)
    by_id = {field.id: (field, definition) for field, definition in fields}
    provided: dict[int, object] = {}
    for answer in answers:
        if answer.field_id in provided:
            raise _invalid_answer(answer.field_id, "This field is answered more than once.")
        if answer.field_id not in by_id:
            raise _invalid_answer(answer.field_id, "This field is not part of this form.")
        provided[answer.field_id] = answer.value

    title = form.default_title
    description = form.default_description
    custom_values: list[CustomFieldValueInput] = []
    stored: dict[str, object] = {}
    for field_row, definition in fields:
        raw = provided.get(field_row.id)
        if field_row.kind == "title":
            if raw is not None and not isinstance(raw, str):
                raise _invalid_answer(field_row.id, "Title answers are text.")
            value = raw.strip() if isinstance(raw, str) else ""
            if len(value) > 500:
                raise _invalid_answer(field_row.id, "Title is longer than 500 characters.")
            if field_row.is_required and not value:
                raise _invalid_answer(field_row.id, "This field is required.", "required")
            if value:
                title = value
                stored[str(field_row.id)] = value
            continue
        if field_row.kind == "description":
            if raw is not None and not isinstance(raw, str):
                raise _invalid_answer(field_row.id, "Description answers are text.")
            value = raw.strip() if isinstance(raw, str) else ""
            if len(value) > 10_000:
                raise _invalid_answer(field_row.id, "Description is longer than 10000 characters.")
            if field_row.is_required and not value:
                raise _invalid_answer(field_row.id, "This field is required.", "required")
            if value:
                description = value
                stored[str(field_row.id)] = value
            continue
        entry = enabled.get(field_row.custom_field_id or -1)
        if entry is None or definition is None or entry.field.is_archived:
            # The field was disabled after the form was built: required ones
            # cannot be satisfied, so the submission is rejected rather than
            # silently dropping an answer the form still shows.
            if field_row.is_required:
                raise _invalid_answer(
                    field_row.id, "This field is no longer available in the project."
                )
            continue
        if raw is not None and len(json.dumps(raw, default=str)) > MAX_ANSWER_BYTES:
            raise _invalid_answer(field_row.id, "Answer is too large.")
        try:
            parsed = parse_value(definition, raw, f"values.{field_row.id}")
        except AppError:
            # Never echo the workspace field name/definition detail to an
            # anonymous submitter; the form-field id is enough to locate it.
            raise _invalid_answer(
                field_row.id, "That answer is not valid for this question."
            ) from None
        if field_row.is_required and parsed is None:
            raise _invalid_answer(field_row.id, "This field is required.", "required")
        if parsed is not None:
            custom_values.append(
                CustomFieldValueInput(field_id=definition.id, value=parsed.value_json)
            )
            stored[str(field_row.id)] = parsed.value_json

    resolved_title = (title or form.name).strip()[:500] or form.name
    return _AnswerPlan(
        title=resolved_title,
        description=description,
        custom_field_values=custom_values,
        stored=stored,
    )


def _task_payload(form: Form, plan: _AnswerPlan) -> TaskCreate:
    due_date = None
    if form.default_due_days is not None:
        due_date = utcnow().date() + timedelta(days=form.default_due_days)
    return TaskCreate(
        title=plan.title,
        description_json=_lexical_from_text(plan.description) if plan.description else None,
        priority=cast(Any, form.default_priority),
        assignee_id=form.default_assignee_id,
        due_date=due_date,
        custom_field_values=plan.custom_field_values or None,
    )


async def _apply_default_tags(
    db: AsyncSession, project: Project, task: Task, tag_ids: Sequence[int]
) -> None:
    if not tag_ids:
        return
    valid = set(
        (
            await db.scalars(
                select(Tag.id).where(
                    Tag.id.in_(list(tag_ids)), Tag.workspace_id == project.workspace_id
                )
            )
        ).all()
    )
    for tag_id in dict.fromkeys(int(value) for value in tag_ids):
        if tag_id in valid:
            db.add(TaskTag(task_id=task.id, tag_id=tag_id))


async def _cleanup_stored(storage: StorageBackend | None, keys: Sequence[str]) -> None:
    """Best-effort removal of stored objects after a failed transaction."""
    if storage is None:
        return
    for key in keys:
        try:
            await asyncio.to_thread(storage.delete, key)
        except Exception:  # noqa: BLE001 - the orphan sweep is the backstop
            pass


def _decode_attachments(
    attachments: Sequence[FormAttachmentInput], max_bytes: int
) -> list[FormUpload]:
    """Base64 internal attachments -> uploads, bounded by count and size."""
    if len(attachments) > MAX_SUBMISSION_FILES:
        raise validation_error(
            "too_many_files",
            f"At most {MAX_SUBMISSION_FILES} files can be attached.",
            "attachments",
            "Remove some files.",
        )
    uploads: list[FormUpload] = []
    for item in attachments:
        try:
            data = base64.b64decode(item.data_base64, validate=True)
        except binascii.Error, ValueError:
            raise validation_error(
                "invalid_attachment",
                "An attachment is not valid base64.",
                "attachments",
                "Send base64-encoded file bytes.",
            ) from None
        if max_bytes and len(data) > max_bytes:
            raise AppError("file_too_large", "The file exceeds the maximum upload size.", 413)
        uploads.append(
            FormUpload(
                filename=item.filename,
                content_type=item.content_type,
                fileobj=io.BytesIO(data),
            )
        )
    return uploads


async def _store_attachments(
    db: AsyncSession,
    task: Task,
    actor: User,
    uploads: Sequence[FormUpload],
    storage: StorageBackend,
    max_bytes: int,
) -> list[str]:
    """Store uploads and add attachment rows; returns stored keys for cleanup."""
    if len(uploads) > MAX_SUBMISSION_FILES:
        raise validation_error(
            "too_many_files",
            f"At most {MAX_SUBMISSION_FILES} files can be attached.",
            "files",
            "Remove some files.",
        )
    stored_keys: list[str] = []
    for upload in uploads:
        safe_name = sanitize_filename(upload.filename or "file")
        try:
            stored = await asyncio.to_thread(
                storage.put, upload.fileobj, filename=safe_name, max_bytes=max_bytes
            )
        except FileTooLargeError:
            await _cleanup_stored(storage, stored_keys)
            raise AppError(
                "file_too_large", "The file exceeds the maximum upload size.", 413
            ) from None
        except Exception:
            await _cleanup_stored(storage, stored_keys)
            raise
        stored_keys.append(stored.key)
        db.add(
            Attachment(
                task_id=task.id,
                comment_id=None,
                uploaded_by=actor.id,
                filename=safe_name,
                content_type=sniff_content_type(stored.prefix, upload.content_type),
                size_bytes=stored.size,
                sha256=stored.sha256,
                storage_key=stored.key,
            )
        )
    return stored_keys


async def _notify_form_owner(
    db: AsyncSession,
    form: Form,
    project: Project,
    task: Task,
    actor: User | None,
    activity: ActivityEventRow,
) -> None:
    if form.created_by_id is None:
        return
    if actor is not None and form.created_by_id == actor.id:
        return
    recipient = await db.get(User, form.created_by_id)
    if recipient is None or recipient.is_disabled:
        return
    if not await user_can_access_project(db, recipient, project.id):
        return
    await create_notification(
        db,
        user_id=recipient.id,
        type="task_update",
        title=f"New submission: {form.name}",
        project_id=project.id,
        task_id=task.id,
        activity_id=activity.id,
        actor_id=actor.id if actor is not None else None,
        body=f"A form submission created {project.key_prefix}-{task.task_number}.",
        url_path=f"/projects/{project.id}?task={task.id}",
        payload={"form_id": form.id},
    )


async def _create_submission(
    db: AsyncSession,
    *,
    form: Form,
    project: Project,
    plan: _AnswerPlan,
    source: str,
    submitted_by_id: int | None,
    uploads: Sequence[FormUpload],
    storage: StorageBackend | None,
    max_attachment_bytes: int,
    actor: User | None = None,
    status: str = "accepted",
    stored_keys: list[str] | None = None,
) -> tuple[FormSubmission, ActivityEventRow | None, ActivityEventRow | None]:
    """Create the task (accepted only), the history row and the activity event."""
    if status != "accepted":
        row = FormSubmission(
            form_id=form.id,
            task_id=None,
            source=source,
            status=status,
            values={},
            submitted_by_id=submitted_by_id,
        )
        db.add(row)
        await db.flush()
        return row, None, None

    resolved_actor = actor or await _submission_actor(db, form, project, public=source == "public")
    payload = _task_payload(form, plan)
    if payload.assignee_id is not None:
        assignee = await db.get(User, payload.assignee_id)
        if (
            assignee is None
            or assignee.is_disabled
            or await effective_project_role(db, assignee, project) is None
        ):
            payload.assignee_id = None
    try:
        task, task_activity, _project = await create_task_in_transaction(
            db, resolved_actor, project.id, payload
        )
    except AppError:
        if source == "public":
            # Task-layer validation (a project-required field missing from
            # the form, a stale status, ...) must never leak field names or
            # project metadata to an anonymous submitter.
            raise AppError(
                "form_submission_invalid",
                "The submission could not be processed. Contact the form owner.",
                422,
            ) from None
        raise
    await _apply_default_tags(db, project, task, form.default_tag_ids or [])
    if uploads:
        if storage is None:  # pragma: no cover - the API always passes one
            raise AppError("storage_unavailable", "Attachment storage is not available.", 503)
        keys = await _store_attachments(
            db, task, resolved_actor, uploads, storage, max_attachment_bytes
        )
        if stored_keys is not None:
            stored_keys.extend(keys)
    row = FormSubmission(
        form_id=form.id,
        task_id=task.id,
        source=source,
        status=status,
        values=plan.stored,
        submitted_by_id=submitted_by_id,
    )
    db.add(row)
    form.submission_count += 1
    await db.flush()
    form_activity = await record_activity(
        db,
        workspace_id=project.workspace_id,
        project_id=project.id,
        task_id=task.id,
        actor_id=submitted_by_id,
        verb="form.submitted",
        changes={
            "form_id": form.id,
            "submission_id": row.id,
            "source": source,
        },
    )
    await _notify_form_owner(db, form, project, task, actor, form_activity)
    return row, task_activity, form_activity


async def submit_internal(
    db: AsyncSession,
    user: User,
    project_id: int,
    form_id: int,
    payload: FormSubmit,
    *,
    storage: StorageBackend | None = None,
    max_attachment_bytes: int = 0,
) -> FormSubmissionRead:
    """Submit a form as a signed-in member (project member+)."""
    project, form = await _scoped_form(db, user, project_id, form_id, "member")
    form = await _lock_form(db, form.id)
    if not _is_open(form, project):
        raise _form_not_accepting()
    plan = await _plan_answers(db, form, project, payload.values)
    uploads = _decode_attachments(payload.attachments, max_attachment_bytes)
    stored_keys: list[str] = []
    try:
        row, task_activity, form_activity = await _create_submission(
            db,
            form=form,
            project=project,
            plan=plan,
            source="internal",
            submitted_by_id=user.id,
            uploads=uploads,
            storage=storage,
            max_attachment_bytes=max_attachment_bytes,
            actor=user,
            stored_keys=stored_keys,
        )
        await db.commit()
    except BaseException:
        await db.rollback()
        await _cleanup_stored(storage, stored_keys)
        raise
    if task_activity is not None:
        await publish_activity_row(db, task_activity)
    if form_activity is not None:
        await publish_activity_row(db, form_activity)
    keys = await _task_keys(db, project, [row.task_id] if row.task_id is not None else [])
    return _submission_read(row, project, keys)


async def get_public_form(db: AsyncSession, token: str) -> PublicFormRead:
    """Sanitized form for a valid, open public token; everything else is 404."""
    form, project = await _form_by_token(db, token)
    if not _is_open(form, project):
        raise _closed_error(public=True)
    enabled = await _enabled_map(db, project.id)
    fields: list[PublicFormField] = []
    for field_row, definition in await _field_rows(db, form.id):
        if field_row.kind == "custom_field":
            entry = enabled.get(field_row.custom_field_id or -1)
            if entry is None or definition is None or definition.is_archived:
                continue
            fields.append(
                PublicFormField(
                    id=field_row.id,
                    kind=cast(Any, field_row.kind),
                    label=field_row.label,
                    help_text=field_row.help_text,
                    is_required=field_row.is_required,
                    field_type=cast(CustomFieldType, definition.field_type),
                    options=field_options(definition),
                )
            )
            continue
        fields.append(
            PublicFormField(
                id=field_row.id,
                kind=cast(Any, field_row.kind),
                label=field_row.label,
                help_text=field_row.help_text,
                is_required=field_row.is_required,
            )
        )
    await _touch_public_token(db, form)
    return PublicFormRead(
        name=form.name,
        description=form.description,
        confirmation_message=form.confirmation_message,
        fields=fields,
    )


async def submit_public(
    db: AsyncSession,
    token: str,
    answers: Sequence[FormAnswerInput],
    *,
    honeypot: str = "",
    client_ip: str = "",
    storage: StorageBackend | None = None,
    max_attachment_bytes: int = 0,
    uploads: Sequence[FormUpload] = (),
    throttle: FormSubmissionThrottle | None = None,
) -> PublicFormSubmitRead:
    """Accept one public submission through a capability token.

    Unknown/revoked/expired/inactive/exhausted tokens are all 404. A filled
    honeypot is recorded as a spam submission and answered exactly like a
    real one. The throttle key is the form plus the source address.
    """
    form, project = await _form_by_token(db, token, lock=True)
    if not _is_open(form, project):
        raise _closed_error(public=True)
    limiter = throttle or FormSubmissionThrottle()
    if not limiter.allow(f"{form.id}:{client_ip or 'unknown'}"):
        raise AppError("rate_limited", "Too many submissions; try again later.", 429)
    if honeypot.strip():
        await _create_submission(
            db,
            form=form,
            project=project,
            plan=_AnswerPlan(title=form.name, description=None),
            source="public",
            submitted_by_id=None,
            uploads=(),
            storage=storage,
            max_attachment_bytes=max_attachment_bytes,
            status="spam",
        )
        await db.commit()
        return PublicFormSubmitRead(
            confirmation_message=form.confirmation_message,
            redirect_url=form.redirect_url,
        )

    plan = await _plan_answers(db, form, project, answers)
    form.public_token_last_used_at = utcnow()
    stored_keys: list[str] = []
    try:
        row, task_activity, form_activity = await _create_submission(
            db,
            form=form,
            project=project,
            plan=plan,
            source="public",
            submitted_by_id=None,
            uploads=uploads,
            storage=storage,
            max_attachment_bytes=max_attachment_bytes,
            stored_keys=stored_keys,
        )
        await db.commit()
    except BaseException:
        await db.rollback()
        await _cleanup_stored(storage, stored_keys)
        raise
    if task_activity is not None:
        await publish_activity_row(db, task_activity)
    if form_activity is not None:
        await publish_activity_row(db, form_activity)
    return PublicFormSubmitRead(
        confirmation_message=form.confirmation_message,
        redirect_url=form.redirect_url,
    )


__all__ = [
    "DEFAULT_RATE_LIMIT",
    "DEFAULT_RATE_WINDOW_SECONDS",
    "HONEYPOT_FIELD",
    "MAX_ANSWER_BYTES",
    "MAX_SUBMISSION_FILES",
    "MAX_VALUES_JSON_BYTES",
    "FormSubmissionThrottle",
    "FormUpload",
    "create_form",
    "delete_form",
    "get_form",
    "get_public_form",
    "get_submission",
    "list_forms",
    "list_submissions",
    "new_public_token",
    "public_path",
    "regenerate_token",
    "revoke_token",
    "sha256_hex",
    "submit_internal",
    "submit_public",
    "update_form",
]

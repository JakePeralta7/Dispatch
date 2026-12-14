"""Task file attachments: streaming upload, scoped download, soft delete.

Every operation resolves attachment -> task -> project first, so an
invisible attachment is indistinguishable from a missing one (404),
including downloads. Bytes live only in the storage backend; the
``attachment`` row holds metadata plus the server-generated storage key.
Uploads stream through the backend in chunks with the size cap enforced
while streaming -- a file is never loaded whole into memory here.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from typing import Annotated, BinaryIO
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.activity import record_activity
from app.api.deps import Caller, DbSession
from app.api.errors import conflict, forbidden, not_found, validation_error
from app.api.schemas.attachments import AttachmentRead, attachment_read
from app.api.schemas.common import Items
from app.errors import AppError
from app.models import Attachment, Comment, Project, Task, User, utcnow
from app.services.authz import has_role
from app.services.tasks import publish_activity_row, resolve_task
from app.storage import (
    FileTooLargeError,
    StorageBackend,
    build_storage_backend,
    sanitize_filename,
    sniff_content_type,
)

logger = logging.getLogger("dispatch.attachments")

router = APIRouter(tags=["attachments"])

MAX_ATTACHMENTS_PER_TASK = 100


def _backend(request: Request) -> StorageBackend:
    """The app's resolved storage backend (settings-selected at startup).

    ``create_app`` always installs one on ``app.state``; a hand-built
    factory without one resolves by settings name through the same
    ``STORAGE_BACKENDS`` map and caches it, rather than hardwiring the
    local backend here.
    """
    backend: StorageBackend | None = getattr(request.app.state, "storage", None)
    if backend is None:
        backend = build_storage_backend(
            request.app.state.settings.storage_backend,
            request.app.state.settings.attachment_dir,
        )
        request.app.state.storage = backend
    return backend


async def _uploaders(db: AsyncSession, attachments: list[Attachment]) -> dict[int, User]:
    ids = {attachment.uploaded_by for attachment in attachments}
    if not ids:
        return {}
    users = (await db.scalars(select(User).where(User.id.in_(ids)))).all()
    return {user.id: user for user in users}


async def _resolve_attachment(
    db: AsyncSession, user: User, attachment_id: int
) -> tuple[Attachment, Task, Project, str]:
    """Live attachment plus its task/project/role; invisible or deleted is 404."""
    attachment = await db.get(Attachment, attachment_id)
    if attachment is None or attachment.deleted_at is not None:
        raise not_found("Attachment")
    task, project, role = await resolve_task(db, user, attachment.task_id)
    return attachment, task, project, role


def _content_disposition(filename: str) -> str:
    """RFC 5987 disposition: ASCII fallback plus UTF-8 filename*."""
    fallback = (
        "".join(ch if 32 <= ord(ch) < 127 and ch not in {'"', "\\"} else "_" for ch in filename)
        or "file"
    )
    encoded = quote(filename, safe="")
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"


def _stream_fileobj(fileobj: BinaryIO) -> Iterator[bytes]:
    try:
        while True:
            chunk = fileobj.read(64 * 1024)
            if not chunk:
                break
            yield chunk
    finally:
        fileobj.close()


@router.post("/tasks/{task_id}/attachments", response_model=AttachmentRead, status_code=201)
async def upload_attachment(
    task_id: int,
    request: Request,
    db: DbSession,
    current: Caller,
    file: Annotated[UploadFile, File()],
    comment_id: Annotated[int | None, Form()] = None,
) -> AttachmentRead:
    """Upload one file (member+), streamed to storage under the size cap."""
    task, _project, _role = await resolve_task(db, current.user, task_id, minimum="member")

    if comment_id is not None:
        comment = await db.get(Comment, comment_id)
        if comment is None or comment.deleted_at is not None or comment.task_id != task.id:
            raise validation_error(
                "invalid_comment",
                "That comment does not belong to this task.",
                "comment_id",
                "Attach the file to this task or to one of its live comments.",
            )

    count = await db.scalar(
        select(func.count())
        .select_from(Attachment)
        .where(Attachment.task_id == task.id, Attachment.deleted_at.is_(None))
    )
    if count is not None and count >= MAX_ATTACHMENTS_PER_TASK:
        raise conflict(
            "attachment_limit",
            f"This task already has the maximum of {MAX_ATTACHMENTS_PER_TASK} attachments.",
        )

    backend = _backend(request)
    max_bytes = request.app.state.settings.attachment_max_bytes
    safe_name = sanitize_filename(file.filename or "file")
    # The multipart spool is already on disk/in memory at the framework
    # layer; storage streams it in chunks from here and caps the size
    # while streaming, aborting and cleaning the partial object on excess.
    file.file.seek(0)
    try:
        stored = await asyncio.to_thread(
            backend.put,
            file.file,
            filename=safe_name,
            max_bytes=max_bytes,
        )
    except FileTooLargeError:
        raise AppError(
            "file_too_large",
            "The file exceeds the maximum upload size.",
            413,
        ) from None

    attachment = Attachment(
        task_id=task.id,
        comment_id=comment_id,
        uploaded_by=current.user.id,
        filename=safe_name,
        content_type=sniff_content_type(stored.prefix, file.content_type),
        size_bytes=stored.size,
        sha256=stored.sha256,
        storage_key=stored.key,
    )
    db.add(attachment)
    try:
        await db.flush()
        row = await record_activity(
            db,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            task_id=task.id,
            actor_id=current.user.id,
            verb="attachment.added",
            changes={"filename": safe_name},
        )
        await db.commit()
    except BaseException:
        await db.rollback()
        try:
            await asyncio.to_thread(backend.delete, stored.key)
        except Exception:  # noqa: BLE001 - orphan sweep is Task 13
            logger.exception("failed to clean up storage object after a failed upload")
        raise
    await publish_activity_row(row)
    await db.refresh(attachment)
    return attachment_read(attachment, current.user)


@router.get("/tasks/{task_id}/attachments", response_model=Items[AttachmentRead])
async def list_attachments(task_id: int, db: DbSession, current: Caller) -> Items[AttachmentRead]:
    """Attachment metadata for one task (viewer+), oldest first."""
    task, _project, _role = await resolve_task(db, current.user, task_id)
    attachments = list(
        (
            await db.scalars(
                select(Attachment)
                .where(Attachment.task_id == task.id, Attachment.deleted_at.is_(None))
                .order_by(Attachment.created_at, Attachment.id)
            )
        ).all()
    )
    uploaders = await _uploaders(db, attachments)
    return Items(
        items=[
            attachment_read(attachment, uploaders[attachment.uploaded_by])
            for attachment in attachments
        ]
    )


@router.get("/attachments/{attachment_id}/download")
async def download_attachment(
    attachment_id: int, request: Request, db: DbSession, current: Caller
) -> StreamingResponse:
    """Stream one attachment (viewer+); soft-deleted/invisible is 404."""
    attachment, _task, _project, _role = await _resolve_attachment(db, current.user, attachment_id)
    if not attachment.storage_key:
        raise not_found("Attachment")
    try:
        fileobj = _backend(request).open(attachment.storage_key)
    except FileNotFoundError, OSError, ValueError:
        raise not_found("Attachment") from None
    return StreamingResponse(
        _stream_fileobj(fileobj),
        media_type=attachment.content_type,
        headers={
            "Content-Disposition": _content_disposition(attachment.filename),
            "Content-Length": str(attachment.size_bytes),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/attachments/{attachment_id}", status_code=204)
async def delete_attachment(
    attachment_id: int, request: Request, db: DbSession, current: Caller
) -> Response:
    """Soft-delete an attachment (uploader or project admin+).

    The row goes away in-transaction and commits first; deleting the
    storage object afterwards is best-effort -- a failure is logged and
    never fails the request (orphan sweep is Task 13's job).
    """
    attachment, task, _project, role = await _resolve_attachment(db, current.user, attachment_id)
    if attachment.uploaded_by != current.user.id and not has_role(role, "admin"):
        raise forbidden()
    locked = await db.scalar(
        select(Attachment)
        .where(Attachment.id == attachment.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None or locked.deleted_at is not None:
        raise not_found("Attachment")
    filename = locked.filename
    storage_key = locked.storage_key
    locked.deleted_at = utcnow()
    row = await record_activity(
        db,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        task_id=task.id,
        actor_id=current.user.id,
        verb="attachment.deleted",
        changes={"filename": filename},
    )
    await db.commit()
    await publish_activity_row(row)
    if storage_key:
        try:
            await asyncio.to_thread(_backend(request).delete, storage_key)
        except Exception:  # noqa: BLE001 - logged; row stays soft-deleted
            logger.exception(
                "failed to delete storage object for attachment %s",
                attachment_id,
            )
    return Response(status_code=204)

"""Attachment models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.api.schemas.users import UserRef, user_ref
from app.models import Attachment, User


class AttachmentRead(BaseModel):
    id: int
    task_id: int
    comment_id: int | None
    uploaded_by: int
    uploader: UserRef
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    created_at: datetime
    updated_at: datetime


def attachment_read(attachment: Attachment, uploader: User) -> AttachmentRead:
    return AttachmentRead(
        id=attachment.id,
        task_id=attachment.task_id,
        comment_id=attachment.comment_id,
        uploaded_by=attachment.uploaded_by,
        uploader=user_ref(uploader),
        filename=attachment.filename,
        content_type=attachment.content_type,
        size_bytes=attachment.size_bytes,
        sha256=attachment.sha256,
        created_at=attachment.created_at,
        updated_at=attachment.updated_at,
    )

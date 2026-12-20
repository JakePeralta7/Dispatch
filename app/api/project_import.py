"""Project import endpoint: bounded multipart read, then the import service.

This router only adapts HTTP: it streams the uploaded archive through the
byte cap and forwards the workspace, dry-run flag and optional user_map to
app.services.project_import, which owns parsing, validation, mapping,
authorization and the import transaction.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile

from app.api.deps import Caller, DbSession
from app.errors import AppError
from app.schemas.export import ProjectImportRead
from app.services import project_import as import_service
from app.services.project_import import MAX_IMPORT_BYTES

router = APIRouter(tags=["import"])

_READ_CHUNK_BYTES = 1024 * 1024


async def _read_capped(file: UploadFile) -> bytes:
    """Read the upload in chunks, failing once it exceeds MAX_IMPORT_BYTES."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_IMPORT_BYTES:
            raise AppError(
                "file_too_large",
                f"The import file exceeds the {MAX_IMPORT_BYTES // (1024 * 1024)} MiB limit.",
                413,
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/projects/import", response_model=ProjectImportRead)
async def import_project(
    db: DbSession,
    current: Caller,
    workspace_id: Annotated[int, Form()],
    file: Annotated[UploadFile, File()],
    dry_run: Annotated[bool, Form()] = False,
    user_map: Annotated[str | None, Form()] = None,
) -> ProjectImportRead:
    """Import a project archive into a workspace (member+).

    With dry_run=true nothing is written: the report carries the planned
    counts, warnings, errors and an id_map preview. A real import is
    all-or-nothing and records a project.imported activity event.
    """
    content = await _read_capped(file)
    return await import_service.import_project(
        db,
        current.user,
        workspace_id=workspace_id,
        content=content,
        dry_run=dry_run,
        user_map=user_map,
    )

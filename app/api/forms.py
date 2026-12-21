"""Form HTTP routes: builder CRUD, public intake and submission history.

Authenticated routes are thin adapters over app.services.forms and follow the
repo's project-private rules (viewer+ reads, admin+ builder writes, member+
submissions). The public pair is deliberately unauthenticated: the token in
the path is the capability, the response is sanitized, and a bad/revoked/
expired token is the same 404 as an unknown one. The submission route is the
one sanctioned CSRF exemption outside Bearer tokens (see app.auth.middleware):
it never reads a session or cookie, only the capability token.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from pydantic import TypeAdapter, ValidationError

from app.api.deps import Caller, DbSession
from app.api.errors import validation_error
from app.auth.net import client_ip
from app.schemas.common import Items
from app.schemas.forms import (
    FormAnswerInput,
    FormCreate,
    FormCreated,
    FormPatch,
    FormRead,
    FormSubmissionRead,
    FormSubmit,
    FormTokenRead,
    PublicFormRead,
    PublicFormSubmitRead,
)
from app.services import forms as form_service
from app.services.forms import (
    MAX_VALUES_JSON_BYTES,
    FormSubmissionThrottle,
    FormUpload,
)

router = APIRouter(tags=["forms"])

#: The public submission body carries the answer list as a JSON string inside
#: multipart, so the file upload and the answers share one request.
_ANSWER_LIST = TypeAdapter(list[FormAnswerInput])

_PUBLIC_CACHE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}


# --- builder ----------------------------------------------------------------


@router.get("/projects/{project_id}/forms", response_model=Items[FormRead])
async def list_forms(project_id: int, db: DbSession, current: Caller) -> Items[FormRead]:
    """List a project's forms (viewer+)."""
    return await form_service.list_forms(db, current.user, project_id)


@router.post("/projects/{project_id}/forms", response_model=FormCreated, status_code=201)
async def create_form(
    project_id: int, payload: FormCreate, db: DbSession, current: Caller
) -> FormCreated:
    """Create a form and mint its first public token (admin+).

    The plaintext token is returned exactly once; only its hash is stored.
    """
    return await form_service.create_form(db, current.user, project_id, payload)


@router.get("/projects/{project_id}/forms/{form_id}", response_model=FormRead)
async def get_form(project_id: int, form_id: int, db: DbSession, current: Caller) -> FormRead:
    """Read one form with its ordered builder fields (viewer+)."""
    return await form_service.get_form(db, current.user, project_id, form_id)


@router.patch("/projects/{project_id}/forms/{form_id}", response_model=FormRead)
async def update_form(
    project_id: int, form_id: int, payload: FormPatch, db: DbSession, current: Caller
) -> FormRead:
    """Edit a form; ``fields`` replaces the ordered list (admin+)."""
    return await form_service.update_form(db, current.user, project_id, form_id, payload)


@router.delete("/projects/{project_id}/forms/{form_id}", status_code=204)
async def delete_form(project_id: int, form_id: int, db: DbSession, current: Caller) -> Response:
    """Delete a form and its submission history (admin+)."""
    await form_service.delete_form(db, current.user, project_id, form_id)
    return Response(status_code=204)


@router.post("/projects/{project_id}/forms/{form_id}/token", response_model=FormTokenRead)
async def regenerate_form_token(
    project_id: int, form_id: int, db: DbSession, current: Caller
) -> FormTokenRead:
    """Regenerate the public link token; the old link stops working (admin+)."""
    return await form_service.regenerate_token(db, current.user, project_id, form_id)


@router.delete("/projects/{project_id}/forms/{form_id}/token", status_code=204)
async def revoke_form_token(
    project_id: int, form_id: int, db: DbSession, current: Caller
) -> Response:
    """Revoke the public link (idempotent, admin+); it becomes a 404."""
    await form_service.revoke_token(db, current.user, project_id, form_id)
    return Response(status_code=204)


# --- submissions (authenticated) --------------------------------------------


@router.get(
    "/projects/{project_id}/forms/{form_id}/submissions",
    response_model=Items[FormSubmissionRead],
)
async def list_form_submissions(
    project_id: int,
    form_id: int,
    db: DbSession,
    current: Caller,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> Items[FormSubmissionRead]:
    """Submission history, newest first, with created-task links (viewer+)."""
    return await form_service.list_submissions(
        db, current.user, project_id, form_id, limit=limit, offset=offset
    )


@router.get(
    "/projects/{project_id}/forms/{form_id}/submissions/{submission_id}",
    response_model=FormSubmissionRead,
)
async def get_form_submission(
    project_id: int,
    form_id: int,
    submission_id: int,
    db: DbSession,
    current: Caller,
) -> FormSubmissionRead:
    """One submission with its created-task link (viewer+)."""
    return await form_service.get_submission(db, current.user, project_id, form_id, submission_id)


@router.post(
    "/projects/{project_id}/forms/{form_id}/submissions",
    response_model=FormSubmissionRead,
    status_code=201,
)
async def submit_form(
    project_id: int,
    form_id: int,
    payload: FormSubmit,
    request: Request,
    db: DbSession,
    current: Caller,
) -> FormSubmissionRead:
    """Submit a form as a signed-in member, creating a task (member+)."""
    settings = request.app.state.settings
    return await form_service.submit_internal(
        db,
        current.user,
        project_id,
        form_id,
        payload,
        storage=getattr(request.app.state, "storage", None),
        max_attachment_bytes=settings.attachment_max_bytes,
    )


# --- public capability routes ------------------------------------------------


@router.get(
    "/public/forms/{token}",
    response_model=PublicFormRead,
    responses={
        404: {
            "description": (
                "Unknown, revoked, expired, inactive or exhausted token (all indistinguishable)."
            )
        }
    },
)
async def read_public_form(token: str, response: Response, db: DbSession) -> PublicFormRead:
    """Sanitized form for a valid public token; anything else is 404.

    No project, member, default or task detail is ever returned here.
    """
    response.headers.update(_PUBLIC_CACHE_HEADERS)
    return await form_service.get_public_form(db, token)


@router.post(
    "/public/forms/{token}/submissions",
    response_model=PublicFormSubmitRead,
    status_code=201,
    responses={
        404: {
            "description": (
                "Unknown, revoked, expired, inactive or exhausted token (all indistinguishable)."
            )
        },
        413: {"description": "An attachment exceeds the instance upload size cap."},
        422: {
            "description": (
                "Malformed answers, a required answer missing, or a question "
                "the form cannot currently collect. Field names are never echoed."
            )
        },
        429: {
            "description": ("Too many attempts: 10 per 300 seconds per form and source address.")
        },
    },
)
async def submit_public_form(
    token: str,
    request: Request,
    response: Response,
    db: DbSession,
    values: Annotated[
        str,
        Form(description="JSON array of {field_id, value} answers."),
    ],
    files: Annotated[
        list[UploadFile] | None,
        File(description="Optional attachments (bounded by count and the instance size cap)."),
    ] = None,
    website: Annotated[
        str,
        Form(description="Honeypot field; real submitters leave it empty."),
    ] = "",
) -> PublicFormSubmitRead:
    """Submit through a public token (no session, CSRF-exempt, rate limited)."""
    response.headers.update(_PUBLIC_CACHE_HEADERS)
    if len(values) > MAX_VALUES_JSON_BYTES:
        raise validation_error(
            "validation_error", "Request validation failed.", "values", "Answers are too large."
        )
    try:
        answers = _ANSWER_LIST.validate_json(values)
    except ValidationError:
        raise validation_error(
            "validation_error",
            "Request validation failed.",
            "values",
            "Send a JSON array of {field_id, value} answers.",
        ) from None
    uploads = [
        FormUpload(
            filename=upload.filename or "file",
            content_type=upload.content_type,
            fileobj=upload.file,
        )
        for upload in (files or [])
    ]
    for upload in uploads:
        upload.fileobj.seek(0)
    settings = request.app.state.settings
    throttle: FormSubmissionThrottle | None = getattr(
        request.app.state, "form_submission_throttle", None
    )
    return await form_service.submit_public(
        db,
        token,
        answers,
        honeypot=website,
        client_ip=client_ip(request, settings),
        storage=getattr(request.app.state, "storage", None),
        max_attachment_bytes=settings.attachment_max_bytes,
        uploads=uploads,
        throttle=throttle,
    )


__all__ = ["router"]

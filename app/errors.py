"""The canonical API error envelope and its exception handlers.

Every API error is an ``application/problem+json`` (RFC 9457) object::

    {
      "type": "about:blank",
      "title": "Validation error",
      "status": 422,
      "detail": "Request validation failed.",
      "instance": "/api/v1/projects",
      "code": "validation_error",
      "request_id": "6f1c...",
      "errors": [{"field": "name", "code": "missing", "detail": "Field required"}],
      "message": "Request validation failed.",
      "fields": {"name": ["Field required"]}
    }

``type``/``title``/``status``/``detail``/``instance`` are the RFC 9457
problem members; ``code``, ``request_id`` and ``errors`` are Dispatch
extensions. ``message`` and ``fields`` are deprecated legacy aliases kept
for existing clients until they migrate: ``message`` mirrors ``detail`` and
``fields`` is the field -> messages map derived from ``errors``. Raise
``AppError`` anywhere in request handling to produce that shape with a
chosen HTTP status.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.logging_config import request_id_var

logger = logging.getLogger("dispatch.errors")

#: Media type of every error response (RFC 9457). Clients also accept plain
#: ``application/json``; the body is ordinary JSON either way.
PROBLEM_CONTENT_TYPE = "application/problem+json"

#: RFC 9457 ``type`` when an error has no app-specific problem URI.
DEFAULT_PROBLEM_TYPE = "about:blank"


class FieldError(BaseModel):
    """One field-level error inside the envelope's ``errors`` array."""

    field: str
    code: str
    detail: str


class ErrorResponse(BaseModel):
    """Canonical error body: RFC 9457 problem details + Dispatch extensions.

    Documented on the API operations in the OpenAPI schema, so generated
    clients know the envelope. ``message`` and ``fields`` are deprecated
    legacy aliases (mirroring ``detail`` and ``errors``) kept during the
    client migration.
    """

    type: str = DEFAULT_PROBLEM_TYPE
    title: str
    status: int
    detail: str
    instance: str | None = None
    code: str
    request_id: str | None = None
    errors: list[FieldError] | None = None
    # Deprecated legacy aliases; kept until API consumers migrate.
    message: str
    fields: dict[str, list[str]] | None = None


class AppError(Exception):
    """An application error rendered as a canonical problem+json body."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 400,
        *,
        fields: dict[str, list[str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.fields = fields


def _title(code: str) -> str:
    """Short human-readable summary of the error type."""
    return code.replace("_", " ").strip().capitalize() or "Error"


def _field_errors(fields: dict[str, list[str]] | None, code: str) -> list[FieldError] | None:
    if not fields:
        return None
    return [
        FieldError(field=field, code=code, detail=message)
        for field, messages in fields.items()
        for message in messages
    ]


def problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    message: str,
    fields: dict[str, list[str]] | None = None,
    errors: list[FieldError] | None = None,
) -> JSONResponse:
    """Render one canonical problem+json response.

    Shared by the exception handlers and by middleware that must answer
    before reaching a handler (the setup/CSRF guards), so every API error
    carries the same members, request id and legacy aliases.
    """
    body: dict[str, object] = {
        "type": DEFAULT_PROBLEM_TYPE,
        "title": _title(code),
        "status": status,
        "detail": message,
        "instance": request.url.path,
        "code": code,
        # Deprecated alias for ``detail``.
        "message": message,
    }
    request_id = getattr(request.state, "request_id", None) or request_id_var.get()
    if request_id:
        body["request_id"] = request_id
    if fields:
        # Deprecated alias for the ``errors`` array.
        body["fields"] = fields
    resolved_errors = errors if errors is not None else _field_errors(fields, code)
    if resolved_errors:
        body["errors"] = [error.model_dump() for error in resolved_errors]
    return JSONResponse(status_code=status, content=body, media_type=PROBLEM_CONTENT_TYPE)


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return problem_response(
        request,
        status=exc.status,
        code=exc.code,
        message=exc.message,
        fields=exc.fields,
    )


def _field_path(loc: Sequence[object]) -> str:
    # Validation locations start with the input source ("body", "query", ...);
    # the field path clients care about is what follows it.
    parts = [str(part) for part in loc[1:]] if loc else []
    return ".".join(parts) if parts else "body"


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    fields: dict[str, list[str]] = {}
    errors: list[FieldError] = []
    for error in exc.errors():
        path = _field_path(error["loc"])
        message = str(error["msg"])
        fields.setdefault(path, []).append(message)
        errors.append(
            FieldError(field=path, code=str(error.get("type") or "invalid"), detail=message)
        )
    return problem_response(
        request,
        status=422,
        code="validation_error",
        message="Request validation failed.",
        fields=fields,
        errors=errors,
    )


_HTTP_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
}


async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    message = exc.detail if isinstance(exc.detail, str) else "Request failed."
    code = _HTTP_CODES.get(exc.status_code, "http_error")
    return problem_response(request, status=exc.status_code, code=code, message=message)


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error", extra={"path": request.url.path})
    return problem_response(
        request,
        status=500,
        code="internal_error",
        message="Internal server error.",
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach every error handler to *app* (Ampy3 registration pattern)."""

    @app.exception_handler(AppError)
    async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return await app_error_handler(request, exc)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        return await validation_error_handler(request, exc)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return await http_error_handler(request, exc)

    @app.exception_handler(Exception)
    async def _handle_unhandled(request: Request, exc: Exception) -> JSONResponse:
        return await unhandled_error_handler(request, exc)


#: OpenAPI responses shared by every API operation: the canonical envelope
#: on validation failures and as the fallback for every other error status.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {
        "model": ErrorResponse,
        "description": (
            "Request validation failed; field errors are in `errors` "
            "(and the deprecated `fields` map)."
        ),
    },
    "default": {
        "model": ErrorResponse,
        "description": (
            "Error envelope (`application/problem+json`): RFC 9457 members "
            "plus `code`, `request_id` and `errors`; `message`/`fields` "
            "are deprecated aliases."
        ),
    },
}


# --- shared error constructors -------------------------------------------------
# These live below the HTTP layer so app.auth and app.services can build
# the canonical errors without importing app.api.
# (Moved from app.api.errors, which now re-exports them.)


def not_found(entity: str) -> AppError:
    """Invisible or missing resource: both are deliberately indistinguishable."""
    return AppError("not_found", f"{entity} not found.", 404)


def forbidden() -> AppError:
    """The caller can see the resource but lacks the required role."""
    return AppError("forbidden", "You do not have permission to perform this action.", 403)


def validation_error(code: str, message: str, field: str, detail: str) -> AppError:
    """A domain validation failure shaped like FastAPI's own 422s."""
    return AppError(code, message, 422, fields={field: [detail]})


def conflict(code: str, message: str) -> AppError:
    """A state conflict (duplicate membership, last owner, status in use)."""
    return AppError(code, message, 409)

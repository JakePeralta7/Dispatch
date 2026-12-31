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
      "errors": [{"field": "name", "code": "missing", "detail": "Field required"}]
    }

``type``/``title``/``status``/``detail``/``instance`` are the RFC 9457
problem members; ``code``, ``request_id`` and ``errors`` are Dispatch
extensions. Raise ``AppError`` anywhere in request handling to produce
that shape with a chosen HTTP status.

The shared RFC 9457 envelope/helpers come from ``quoin-web``; Dispatch keeps
its host wire contract here: the OpenAPI models, code-derived titles, status
map, request-id carrier, list-valued field errors and safe unhandled 500.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from quoin_web.fastapi import AppError as SharedAppError
from quoin_web.fastapi import FastAPIProblemConfig
from quoin_web.fastapi import problem_response as shared_problem_response
from quoin_web.problems import (
    DEFAULT_PROBLEM_TYPE,
    DEFAULT_STATUS_CODES,
    FieldError,
    LocationPolicy,
    ProblemPolicy,
    flatten_field_errors,
    flatten_fields,
    status_code,
)
from quoin_web.problems import (
    PROBLEM_CONTENT_TYPE as PROBLEM_CONTENT_TYPE,
)
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.logging_config import request_id_var

logger = logging.getLogger("dispatch.errors")

# PROBLEM_CONTENT_TYPE and DEFAULT_PROBLEM_TYPE are re-exported for callers
# that import the host constants; both are the shared quoin-web values.


class ErrorResponse(BaseModel):
    """Canonical error body: RFC 9457 problem details + Dispatch extensions.

    Documented on the API operations in the OpenAPI schema, so generated
    clients know the envelope. Field-level errors live in ``errors``.
    """

    type: str = DEFAULT_PROBLEM_TYPE
    title: str
    status: int
    detail: str
    instance: str | None = None
    code: str
    request_id: str | None = None
    errors: list[FieldError] | None = None


def _title(code: str) -> str:
    """Short human-readable summary of the error type."""
    return code.replace("_", " ").strip().capitalize() or "Error"


class AppError(SharedAppError):
    """Dispatch's application error, built on the shared ``AppError`` type.

    Preserves Dispatch's historical constructor and attributes: default 400
    status, code-derived title, list-valued ``fields`` messages, and explicit
    5xx messages/fields authored as client-safe (the safe 500 guarantee is the
    unhandled-exception handler, which never includes exception text).
    """

    message: str

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 400,
        *,
        fields: dict[str, list[str]] | None = None,
    ) -> None:
        super().__init__(
            code,
            message,
            status,
            title=_title(code),
            fields=fields,
            field_code=code,
            # Preserve Dispatch's pre-migration wire behavior: explicit AppError
            # 5xx messages/fields are authored as already client-safe. Do not
            # put secrets or untrusted detail in them; unhandled exceptions use
            # the fixed safe 500 handler in unhandled_error_handler instead.
            client_safe=True,
        )
        # quoin-web normalizes field messages to tuples; Dispatch's public
        # AppError.fields has always kept the caller's lists.
        cast(Any, self).fields = {key: list(values) for key, values in self.fields.items()}


def _field_errors(fields: Mapping[str, Sequence[str]] | None, code: str) -> list[FieldError] | None:
    if not fields:
        return None
    return [
        FieldError(field=entry["field"], code=entry["code"], detail=entry["detail"])
        for entry in flatten_fields(fields, code=code)
    ]


def _dispatch_request_id(request: Request) -> str | None:
    """Dispatch's request-id carrier: middleware state first, then context var."""
    stamped = getattr(request.state, "request_id", None)
    if isinstance(stamped, str) and stamped:
        return stamped
    return request_id_var.get()


_PROBLEM_CONFIG = FastAPIProblemConfig(request_id_provider=_dispatch_request_id)


def problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    message: str,
    fields: Mapping[str, Sequence[str]] | None = None,
    errors: Sequence[FieldError | Mapping[str, Any]] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Render one canonical problem+json response.

    Shared by the exception handlers and by middleware that must answer
    before reaching a handler (the setup/CSRF guards), so every API error
    carries the same members and request id. The shared FastAPI helper builds
    the envelope; Dispatch keeps its code-derived title, request-id provider
    and field-error flattening.
    """
    resolved_errors = errors if errors is not None else _field_errors(fields, code)
    return shared_problem_response(
        request,
        status=status,
        code=code,
        detail=message,
        title=_title(code),
        errors=resolved_errors or None,
        headers=headers,
        config=_PROBLEM_CONFIG,
    )


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return problem_response(
        request,
        status=exc.status if exc.status is not None else 400,
        code=exc.code,
        message=exc.message if exc.message is not None else _title(exc.code),
        fields=exc.fields,
    )


_VALIDATION_LOCATION_POLICY = LocationPolicy()


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Shared flattening applies quoin-web's safe validation policy: only
    # allowlisted static Pydantic messages pass through redaction; custom and
    # parsing errors use the safe default. Non-identifier map keys and
    # hyphenated schema/header aliases (Idempotency-Key, X-Push-Endpoint)
    # collapse to "<key>"; extra keys become "<extra>"; identifier-like map
    # keys remain visible because LocationPolicy only sanitizes non-identifiers.
    errors = [
        FieldError(field=entry["field"], code=entry["code"], detail=entry["detail"])
        for entry in flatten_field_errors(exc.errors(), location_policy=_VALIDATION_LOCATION_POLICY)
    ]
    return problem_response(
        request,
        status=422,
        code="validation_error",
        message="Request validation failed.",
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

# Dispatch's HTTPException mapping predates the shared default status map:
# only _HTTP_CODES are named, everything else (including 413/429/5xx) is the
# generic http_error code. Override every shared default before the host map.
_HTTP_PROBLEM_POLICY = ProblemPolicy(
    code_overrides={
        **{status: "http_error" for status in DEFAULT_STATUS_CODES},
        **_HTTP_CODES,
    },
    default_code=lambda _status: "http_error",
)


async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    message = exc.detail if isinstance(exc.detail, str) else "Request failed."
    code = status_code(exc.status_code, policy=_HTTP_PROBLEM_POLICY)
    return problem_response(
        request,
        status=exc.status_code,
        code=code,
        message=message,
        headers=exc.headers or None,
    )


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
        "description": "Request validation failed; field errors are in `errors`.",
    },
    "default": {
        "model": ErrorResponse,
        "description": (
            "Error envelope (`application/problem+json`): RFC 9457 members "
            "plus `code`, `request_id` and `errors`."
        ),
    },
}


# --- shared error constructors -------------------------------------------------
# These live below the HTTP layer so app.auth and app.services can build
# the canonical errors without importing app.api.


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

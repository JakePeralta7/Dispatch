"""The API error body shape and its exception handlers.

Every API error is a JSON object `{"code": str, "message": str}`; validation
failures additionally carry `"fields"` mapping a field path to its error
messages. Raise `AppError` anywhere in request handling to produce that
shape with a chosen HTTP status.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("dispatch.errors")


class AppError(Exception):
    """An application error rendered as `{code, message[, fields]}`."""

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


def _error_body(
    code: str,
    message: str,
    fields: dict[str, list[str]] | None = None,
) -> dict[str, object]:
    body: dict[str, object] = {"code": code, "message": message}
    if fields is not None:
        body["fields"] = fields
    return body


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status,
        content=_error_body(exc.code, exc.message, exc.fields),
    )


def _field_path(loc: Sequence[object]) -> str:
    # Validation locations start with the input source ("body", "query", ...);
    # the field path clients care about is what follows it.
    parts = [str(part) for part in loc[1:]] if loc else []
    return ".".join(parts) if parts else "body"


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    fields: dict[str, list[str]] = {}
    for error in exc.errors():
        path = _field_path(error["loc"])
        fields.setdefault(path, []).append(str(error["msg"]))
    return JSONResponse(
        status_code=422,
        content=_error_body("validation_error", "Request validation failed.", fields),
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
    return JSONResponse(status_code=exc.status_code, content=_error_body(code, message))


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error", extra={"path": request.url.path})
    return JSONResponse(
        status_code=500,
        content=_error_body("internal_error", "Internal server error."),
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


# --- shared error constructors -------------------------------------------------
# These live below the HTTP layer so app.auth and app.services can build
# the canonical {code, message, fields} errors without importing app.api.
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

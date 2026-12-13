"""Shared API error constructors for the ``{code, message, fields}`` shape."""

from __future__ import annotations

from app.errors import AppError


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

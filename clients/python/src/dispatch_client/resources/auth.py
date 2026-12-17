"""``auth`` resource."""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult

__all__ = ["AuthResource"]


class AuthResource:
    """Typed wrappers for the ``auth.*`` operations."""

    operation_ids: tuple[str, ...] = ("auth.me",)

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def me(self) -> OperationResult:
        """The authenticated user (``auth.me``)."""
        return self._execute("auth.me")

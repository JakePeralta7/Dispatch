"""Structural HTTP types for the auth boundary; no web-framework imports."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, Protocol


class ClientLike(Protocol):
    @property
    def host(self) -> str: ...


class UrlLike(Protocol):
    @property
    def scheme(self) -> str: ...


class RequestLike(Protocol):
    @property
    def app(self) -> Any: ...

    @property
    def headers(self) -> Mapping[str, str]: ...

    @property
    def cookies(self) -> Mapping[str, str]: ...

    @property
    def client(self) -> ClientLike | None: ...

    @property
    def url(self) -> UrlLike: ...


class ResponseLike(Protocol):
    def set_cookie(
        self,
        key: str,
        value: str = "",
        *,
        path: str | None = "/",
        max_age: int | None = None,
        httponly: bool = False,
        secure: bool = False,
        samesite: Literal["lax", "strict", "none"] | None = "lax",
    ) -> None: ...

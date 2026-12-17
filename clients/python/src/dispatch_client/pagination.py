"""Pagination: normalize Dispatch list responses and iterate with a hard cap.

Dispatch list endpoints are not uniform: most return an ``Items[...]``
envelope (``{"items": [...]}``), some return a bare array and some include a
total. :class:`Page` normalizes all of them, prefers the ``x-total-count``
header over a body ``total_count``, and computes ``has_more`` from a
``limit + 1`` probe request. :func:`iter_all` never loops forever: offset
always advances and a hard row cap bounds the total.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from .errors import ProtocolError
from .transport import RawResponse

__all__ = [
    "DEFAULT_MAX_ROWS",
    "DEFAULT_PAGE_SIZE",
    "Page",
    "aiter_all",
    "iter_all",
]

#: Plan decision: a single logical listing never yields more than this.
DEFAULT_MAX_ROWS = 1000
DEFAULT_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class Page[T]:
    """One normalized page of a Dispatch list response."""

    items: tuple[T, ...]
    total_count: int | None = None
    has_more: bool = False
    offset: int = 0
    limit: int | None = None

    @property
    def next_offset(self) -> int:
        """Offset to request for the following page."""
        return self.offset + len(self.items)

    @classmethod
    def from_response(
        cls,
        response: RawResponse,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> Page[T]:
        """Normalize a raw list response.

        ``limit`` is the page size the caller asked the server for; the
        response is expected to have been requested with ``limit + 1`` rows so
        that ``has_more`` is reliable. When ``limit`` is ``None``, ``has_more``
        falls back to the reported total count (or ``False`` when unknown).
        """
        payload = _decode(response)
        items, body_total = _items(payload, response)
        total_count = _total_count(response.headers, body_total)
        has_more = False
        if limit is not None:
            has_more = len(items) > limit
            if has_more:
                items = items[:limit]
        elif total_count is not None:
            has_more = offset + len(items) < total_count
        return cls(
            items=tuple(items),
            total_count=total_count,
            has_more=has_more,
            offset=offset,
            limit=limit,
        )


def iter_all[T](
    fetch: Callable[[int, int], RawResponse],
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> Iterator[T]:
    """Yield every row, requesting ``limit + 1`` rows per page.

    ``fetch(offset, request_limit)`` performs the HTTP call with the given
    offset and limit and returns the raw response. Iteration stops when the
    server reports no more rows, when a page is empty, or when ``max_rows``
    rows have been yielded, whichever comes first.
    """
    _validate(page_size, max_rows)
    offset = 0
    rows = 0
    while rows < max_rows:
        display_limit = min(page_size, max_rows - rows)
        response = fetch(offset, display_limit + 1)
        page: Page[T] = Page.from_response(response, limit=display_limit, offset=offset)
        remaining = max_rows - rows
        yield from page.items[:remaining]
        rows += len(page.items)
        offset = page.next_offset
        if not page.items or not page.has_more:
            return


async def aiter_all[T](
    fetch: Callable[[int, int], Awaitable[RawResponse]],
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> AsyncIterator[T]:
    """Async variant of :func:`iter_all` for an awaitable ``fetch``."""
    _validate(page_size, max_rows)
    offset = 0
    rows = 0
    while rows < max_rows:
        display_limit = min(page_size, max_rows - rows)
        response = await fetch(offset, display_limit + 1)
        page: Page[T] = Page.from_response(response, limit=display_limit, offset=offset)
        remaining = max_rows - rows
        for item in page.items[:remaining]:
            yield item
        rows += len(page.items)
        offset = page.next_offset
        if not page.items or not page.has_more:
            return


def _validate(page_size: int, max_rows: int) -> None:
    if page_size < 1:
        raise ValueError("page_size must be >= 1")
    if max_rows < 0:
        raise ValueError("max_rows must be >= 0")


def _decode(response: RawResponse) -> Any:
    if not response.content:
        raise ProtocolError(
            "Dispatch returned an empty list response.",
            status=response.status_code,
            request_id=response.request_id,
        )
    try:
        return json.loads(response.content)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProtocolError(
            "Dispatch returned a list response that is not valid JSON.",
            status=response.status_code,
            request_id=response.request_id,
        ) from exc


def _items(payload: Any, response: RawResponse) -> tuple[list[Any], int | None]:
    if isinstance(payload, list):
        return payload, None
    if isinstance(payload, dict):
        if "items" not in payload or not isinstance(payload["items"], list):
            raise ProtocolError(
                "Dispatch list response is not an Items envelope.",
                status=response.status_code,
                request_id=response.request_id,
            )
        total = payload.get("total_count")
        if total is not None and (isinstance(total, bool) or not isinstance(total, int)):
            raise ProtocolError(
                "Dispatch list response has a non-integer total_count.",
                status=response.status_code,
                request_id=response.request_id,
            )
        return payload["items"], total
    raise ProtocolError(
        "Dispatch list response is neither an array nor an object.",
        status=response.status_code,
        request_id=response.request_id,
    )


def _total_count(headers: Mapping[str, str], body_total: int | None) -> int | None:
    raw = _header(headers, "x-total-count")
    if raw is not None:
        try:
            header_total = int(raw.strip())
        except ValueError:
            header_total = None
        if header_total is not None and header_total >= 0:
            return header_total
    return body_total


def _header(headers: Mapping[str, str], name: str) -> str | None:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None

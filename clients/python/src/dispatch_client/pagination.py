"""Pagination: normalize Dispatch list responses and iterate with a hard cap.

Delegates generic pagination mechanics to ``quoin-client`` while preserving
Dispatch's public API and error taxonomy.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass

from quoin_client.errors import ClientError as _QuoinClientError
from quoin_client.pagination import DEFAULT_MAX_ROWS as _Q_DEFAULT_MAX_ROWS
from quoin_client.pagination import DEFAULT_PAGE_SIZE as _Q_DEFAULT_PAGE_SIZE
from quoin_client.pagination import Page as _QuoinPage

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
DEFAULT_MAX_ROWS = _Q_DEFAULT_MAX_ROWS
DEFAULT_PAGE_SIZE = _Q_DEFAULT_PAGE_SIZE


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
        """Normalize a raw list response."""
        try:
            page = _QuoinPage.from_response(
                response,
                limit=limit,
                offset=offset,
                items_key="items",
                total_key="total_count",
                allow_bare_array=True,
            )
        except _QuoinClientError as exc:
            # Map quoin protocol errors to Dispatch ProtocolError.
            raise ProtocolError(
                _dispatch_message(exc, response),
                status=getattr(exc, "status", response.status_code),
                request_id=getattr(exc, "request_id", response.request_id),
            ) from exc
        return cls(
            items=tuple(page.items),
            total_count=page.total_count,
            has_more=page.has_more,
            offset=page.offset,
            limit=page.limit,
        )


def _dispatch_message(exc: _QuoinClientError, response: RawResponse) -> str:
    detail = exc.message or str(exc)
    lower = detail.lower()
    if "empty" in lower and "body" in lower:
        return "Dispatch returned an empty list response."
    if "not valid json" in lower:
        return "Dispatch returned a list response that is not valid JSON."
    if "no 'items' array" in lower or "has no" in lower:
        return "Dispatch list response is not an Items envelope."
    if "non-integer" in lower and "total" in lower:
        return "Dispatch list response has a non-integer total_count."
    if "neither an array nor an object" in lower or "not an array" in lower:
        return "Dispatch list response is neither an array nor an object."
    return detail


def iter_all[T](
    fetch: Callable[[int, int], RawResponse],
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
    max_rows: int = DEFAULT_MAX_ROWS,
) -> Iterator[T]:
    """Yield every row, requesting ``limit + 1`` rows per page."""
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

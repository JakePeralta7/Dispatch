"""Pagination normalization, limit + 1 probing and the hard row cap."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from dispatch_client.errors import ProtocolError
from dispatch_client.pagination import DEFAULT_MAX_ROWS, Page, aiter_all, iter_all
from dispatch_client.testing import make_response
from dispatch_client.transport import RawResponse


def _page(
    payload: Any,
    *,
    headers: Mapping[str, str] | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> Page[Any]:
    return Page.from_response(
        make_response(200, payload, headers=headers), limit=limit, offset=offset
    )


def test_items_envelope() -> None:
    page = _page({"items": [1, 2, 3]})
    assert page.items == (1, 2, 3)
    assert page.total_count is None
    assert page.has_more is False
    assert page.next_offset == 3


def test_bare_array() -> None:
    page = _page([1, 2])
    assert page.items == (1, 2)
    assert page.total_count is None


def test_body_total_count() -> None:
    page = _page({"items": [1, 2], "total_count": 9}, offset=2)
    assert page.total_count == 9
    assert page.has_more is True


def test_x_total_count_header_wins() -> None:
    page = _page({"items": [1, 2], "total_count": 5}, headers={"X-Total-Count": "9"})
    assert page.total_count == 9


def test_invalid_x_total_count_falls_back_to_body() -> None:
    page = _page({"items": [1], "total_count": 4}, headers={"x-total-count": "nope"})
    assert page.total_count == 4


def test_limit_plus_one_probe_means_has_more() -> None:
    page = _page({"items": [1, 2, 3, 4]}, limit=3)
    assert page.items == (1, 2, 3)
    assert page.has_more is True
    assert page.next_offset == 3


def test_exactly_limit_rows_means_no_more() -> None:
    page = _page({"items": [1, 2, 3]}, limit=3)
    assert page.items == (1, 2, 3)
    assert page.has_more is False


def test_total_count_at_offset() -> None:
    page = _page({"items": [7, 8, 9], "total_count": 9}, offset=6)
    assert page.has_more is False


@pytest.mark.parametrize(
    "response",
    [
        RawResponse(200, {}, b"", None),
        RawResponse(200, {}, b'{"total_count": 1}', None),
        RawResponse(200, {}, b'{"items": "nope"}', None),
        RawResponse(200, {}, b'{"items": [1], "total_count": "1"}', None),
        RawResponse(200, {}, b"42", "req-1"),
        RawResponse(200, {"x-request-id": "req-2"}, b"{not json", "req-2"),
    ],
)
def test_invalid_payloads_raise_protocol_error(response: RawResponse) -> None:
    with pytest.raises(ProtocolError) as excinfo:
        Page.from_response(response)
    assert excinfo.value.request_id == response.request_id


def test_iter_all_requests_limit_plus_one_and_stops_at_the_cap() -> None:
    calls: list[tuple[int, int]] = []

    def fetch(offset: int, limit: int) -> Any:
        calls.append((offset, limit))
        return make_response(200, {"items": [offset + index for index in range(limit)]})

    rows = list(iter_all(fetch, page_size=2, max_rows=10))

    assert rows == list(range(10))
    assert calls == [(0, 3), (2, 3), (4, 3), (6, 3), (8, 3)]


def test_iter_all_stops_when_no_more_rows() -> None:
    calls: list[tuple[int, int]] = []

    def fetch(offset: int, limit: int) -> Any:
        calls.append((offset, limit))
        return make_response(200, {"items": [1]})

    assert list(iter_all(fetch, page_size=5)) == [1]
    assert calls == [(0, 6)]


def test_iter_all_stops_on_an_empty_page() -> None:
    calls: list[tuple[int, int]] = []

    def fetch(offset: int, limit: int) -> Any:
        calls.append((offset, limit))
        return make_response(200, {"items": []})

    assert list(iter_all(fetch)) == []
    assert len(calls) == 1


def test_iter_all_caps_a_server_that_never_stops() -> None:
    calls: list[tuple[int, int]] = []

    def fetch(offset: int, limit: int) -> Any:
        calls.append((offset, limit))
        return make_response(200, {"items": list(range(offset, offset + limit))})

    rows = list(iter_all(fetch, page_size=100, max_rows=5))

    assert rows == list(range(5))
    assert len(calls) == 1


def test_iter_all_with_zero_max_rows_does_nothing() -> None:
    calls: list[tuple[int, int]] = []

    def fetch(offset: int, limit: int) -> Any:
        calls.append((offset, limit))
        return make_response(200, {"items": [1]})

    assert list(iter_all(fetch, max_rows=0)) == []
    assert calls == []


@pytest.mark.parametrize(("page_size", "max_rows"), [(0, 10), (-1, 10), (10, -1)])
def test_iter_all_validates_bounds(page_size: int, max_rows: int) -> None:
    def fetch(offset: int, limit: int) -> Any:  # pragma: no cover - never called
        raise AssertionError("fetch must not be called")

    with pytest.raises(ValueError):
        list(iter_all(fetch, page_size=page_size, max_rows=max_rows))


async def test_aiter_all_matches_iter_all() -> None:
    async def fetch(offset: int, limit: int) -> Any:
        items = [offset + index for index in range(limit)]
        return make_response(200, {"items": items})

    rows = [row async for row in aiter_all(fetch, page_size=2, max_rows=5)]

    assert rows == list(range(5))


def test_default_max_rows_is_one_thousand() -> None:
    assert DEFAULT_MAX_ROWS == 1000

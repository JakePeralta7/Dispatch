"""Shared _shared paths: paged_all range handling and _rows shape checks."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers._shared import paged_all, paged_cursor
from tests.fakes import FakeClient, make_response

ROWS = [{"id": 1}, {"id": 2}, {"id": 3}]


class TestPagedAll:
    def test_page_beyond_end_is_empty_with_real_total(self):
        client = FakeClient([make_response({"items": ROWS})])
        result = paged_all(client, "GET", "/workspaces", page=5, limit=2)
        assert result["items"] == []
        assert result["total_count"] == 3
        assert result["returned_count"] == 0
        assert result["has_more"] is False
        assert result["next_page"] is None

    def test_unexpected_dict_shape_raises_instead_of_empty_list(self):
        client = FakeClient([make_response({"unexpected": ROWS})])
        with pytest.raises(ValueError, match="Items"):
            paged_all(client, "GET", "/workspaces")


class TestPagedCursor:
    def test_missing_integer_cursor_id_raises(self):
        rows = [{"name": "a"}, {"name": "b"}, {"name": "c"}]
        client = FakeClient([make_response({"items": rows})])
        with pytest.raises(ValueError, match="cursor"):
            paged_cursor(
                client, "GET", "/tasks/5/activity", page=2, limit=2, cursor_param="after_id"
            )

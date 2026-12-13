"""Saved-filter read tools (unpaginated list, single get)."""

from __future__ import annotations

from dispatch_mcp.helpers.saved_filters import do_get_saved_filter, do_list_saved_filters
from tests.fakes import FakeClient, make_response

FILTERS = [
    {"id": 1, "name": "Mine", "project_id": None, "criteria": {"assignee_id": "me"}},
    {"id": 2, "name": "DSP open", "project_id": 11, "criteria": {"status_category": "todo"}},
]


class TestListSavedFilters:
    def test_without_project_filter(self):
        client = FakeClient([make_response({"items": FILTERS})])
        result = do_list_saved_filters(client)
        assert result["items"] == FILTERS
        assert result["total_count"] == 2
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/saved-filters")
        assert call.params is None

    def test_with_project_filter_sliced_locally(self):
        client = FakeClient([make_response({"items": FILTERS})])
        result = do_list_saved_filters(client, project_id=11, page=2, limit=1)
        assert result["items"] == FILTERS[1:]
        assert client.calls[0].params == {"project_id": 11}


class TestGetSavedFilter:
    def test_path(self):
        payload = {"id": 2, "name": "DSP open", "criteria": {}}
        client = FakeClient([make_response(payload)])
        assert do_get_saved_filter(client, 2) == payload
        assert (client.calls[0].method, client.calls[0].path) == ("GET", "/saved-filters/2")

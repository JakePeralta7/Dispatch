"""Saved-filter read tools (unpaginated list, single get)."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.saved_filters import (
    do_clear_default_saved_filter,
    do_create_saved_filter,
    do_delete_saved_filter,
    do_get_saved_filter,
    do_list_saved_filters,
    do_set_default_saved_filter,
    do_update_saved_filter,
)
from dispatch_mcp.runtime import DispatchMcpError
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


class TestCreateSavedFilter:
    def test_posts_name_and_criteria_without_project(self):
        criteria = {"assignee_id": "me"}
        client = FakeClient([make_response({"id": 3, "name": "Mine"})])
        do_create_saved_filter(client, "Mine", criteria)
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/saved-filters")
        assert call.json == {
            "name": "Mine",
            "criteria": criteria,
            "layout": "list",
            "sharing": "private",
        }

    def test_sends_view_fields(self):
        client = FakeClient([make_response({"id": 3})])
        do_create_saved_filter(
            client,
            "Calendar",
            {"q": "x"},
            project_id=11,
            layout="calendar",
            sort="priority:desc",
            group_by="status",
            visible_columns=["key", "title"],
            sharing="project",
        )
        assert client.calls[0].json == {
            "name": "Calendar",
            "criteria": {"q": "x"},
            "project_id": 11,
            "layout": "calendar",
            "sort": "priority:desc",
            "group_by": "status",
            "visible_columns": ["key", "title"],
            "sharing": "project",
        }

    def test_includes_project_when_given(self):
        client = FakeClient([make_response({"id": 3})])
        do_create_saved_filter(client, "Mine", {}, project_id=11)
        assert client.calls[0].json == {
            "name": "Mine",
            "criteria": {},
            "project_id": 11,
            "layout": "list",
            "sharing": "private",
        }


class TestUpdateSavedFilter:
    def test_patches_only_given_fields(self):
        client = FakeClient([make_response({"id": 3, "name": "New"})])
        do_update_saved_filter(client, 3, name="New")
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/saved-filters/3")
        assert call.json == {"name": "New"}

    def test_forwards_view_fields_and_version(self):
        client = FakeClient([make_response({"id": 3, "version": 4})])
        do_update_saved_filter(
            client,
            3,
            layout="calendar",
            sort="field:7:asc",
            group_by="field:7",
            visible_columns=["key", "field:7"],
            sharing="project",
            version=3,
        )
        assert client.calls[0].json == {
            "layout": "calendar",
            "sort": "field:7:asc",
            "group_by": "field:7",
            "visible_columns": ["key", "field:7"],
            "sharing": "project",
            "version": 3,
        }


class TestDefaultSavedFilter:
    def test_set_default_puts_the_subresource(self):
        client = FakeClient([make_response({"id": 3, "is_default": True})])
        assert do_set_default_saved_filter(client, 3)["is_default"] is True
        assert (client.calls[0].method, client.calls[0].path) == (
            "PUT",
            "/saved-filters/3/default",
        )

    def test_clear_default_deletes_the_subresource(self):
        client = FakeClient([make_response(None, status=204)])
        assert do_clear_default_saved_filter(client, 3) == {"success": True, "status": 204}
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/saved-filters/3/default",
        )


class TestDeleteSavedFilter:
    def test_requires_confirm_then_deletes(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_saved_filter(client, 3)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        do_delete_saved_filter(client, 3, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/saved-filters/3",
        )

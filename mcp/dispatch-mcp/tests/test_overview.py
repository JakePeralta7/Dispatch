"""Project overview and status-update helpers: routes, bodies and gates."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.overview import (
    do_add_project_resource,
    do_add_status_update_comment,
    do_create_project_status_update,
    do_delete_project_resource,
    do_delete_project_status_update,
    do_delete_status_update_comment,
    do_get_project_overview,
    do_get_project_status_update,
    do_list_project_status_updates,
    do_list_status_update_comments,
    do_reorder_project_resources,
    do_update_project_overview,
    do_update_project_resource,
    do_update_project_status_update,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

BRIEF = {"root": {"type": "root", "children": [{"type": "paragraph", "children": []}]}}


class TestOverviewReads:
    def test_get_project_overview(self):
        payload = {"project_id": 11, "health": "at_risk", "resources": []}
        client = FakeClient([make_response(payload)])
        assert do_get_project_overview(client, 11) == payload
        assert (client.calls[0].method, client.calls[0].path) == (
            "GET",
            "/projects/11/overview",
        )

    def test_list_status_updates_maps_page_to_offset(self):
        rows = [{"id": 2}, {"id": 1}]
        client = FakeClient([make_response({"items": rows})])
        result = do_list_project_status_updates(client, 11, page=2, limit=1)
        assert result["items"] == rows[:1]
        assert result["has_more"] is True
        assert client.calls[0].params == {"offset": 1, "limit": 2}

    def test_list_status_update_comments(self):
        client = FakeClient([make_response({"items": [{"id": 5}]})])
        result = do_list_status_update_comments(client, 11, 4)
        assert result["items"] == [{"id": 5}]
        assert result["total_count"] is None
        assert client.calls[0].path == "/projects/11/status-updates/4/comments"


class TestOverviewWrites:
    def test_update_overview_patches_only_given_fields(self):
        client = FakeClient([make_response({"project_id": 11, "version": 2})])
        do_update_project_overview(client, 11, brief_json=BRIEF, version=1)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/projects/11/overview")
        assert call.json == {"brief_json": BRIEF, "version": 1}

    def test_update_overview_rejects_an_empty_change(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_project_overview(client, 11)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_update_overview_defaults_the_version_to_current(self):
        client = FakeClient(
            [make_response({"version": 3}), make_response({"project_id": 11, "version": 4})]
        )
        do_update_project_overview(client, 11, key_facts=[])
        assert [call.method for call in client.calls] == ["GET", "PATCH"]
        assert client.calls[1].json == {"key_facts": [], "version": 3}

    def test_update_overview_can_clear_the_brief(self):
        client = FakeClient(
            [make_response({"version": 3}), make_response({"project_id": 11, "version": 4})]
        )
        do_update_project_overview(client, 11, clear_brief_json=True)
        assert client.calls[1].json == {"brief_json": None, "version": 3}

    def test_add_project_resource(self):
        client = FakeClient([make_response({"id": 3, "label": "Docs"})])
        do_add_project_resource(client, 11, "Docs", "https://example.com/docs")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/11/overview/resources")
        assert call.json == {"label": "Docs", "url": "https://example.com/docs"}

    def test_update_project_resource(self):
        client = FakeClient([make_response({"id": 3, "label": "New"})])
        do_update_project_resource(client, 11, 3, label="New")
        call = client.calls[0]
        assert (call.method, call.path) == (
            "PATCH",
            "/projects/11/overview/resources/3",
        )
        assert call.json == {"label": "New"}

    def test_reorder_project_resources(self):
        client = FakeClient([make_response({"items": []})])
        do_reorder_project_resources(client, 11, [3, 1, 2])
        call = client.calls[0]
        assert (call.method, call.path) == (
            "PUT",
            "/projects/11/overview/resources/order",
        )
        assert call.json == {"resource_ids": [3, 1, 2]}

    def test_create_status_update(self):
        client = FakeClient([make_response({"id": 4, "state": "on_track"})])
        do_create_project_status_update(client, 11, "on_track", "Weekly", body_json=BRIEF)
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/11/status-updates")
        assert call.json == {"state": "on_track", "title": "Weekly", "body_json": BRIEF}

    def test_update_status_update(self):
        client = FakeClient([make_response({"id": 4, "state": "at_risk"})])
        do_update_project_status_update(client, 11, 4, state="at_risk", version=2)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/projects/11/status-updates/4")
        assert call.json == {"state": "at_risk", "version": 2}

    def test_update_status_update_defaults_the_version_to_current(self):
        client = FakeClient([make_response({"id": 4, "version": 2}), make_response({"id": 4})])
        do_update_project_status_update(client, 11, 4, title="New")
        assert [call.method for call in client.calls] == ["GET", "PATCH"]
        assert client.calls[1].json == {"title": "New", "version": 2}

    def test_update_status_update_can_clear_the_body(self):
        client = FakeClient([make_response({"id": 4, "version": 2}), make_response({"id": 4})])
        do_update_project_status_update(client, 11, 4, clear_body_json=True)
        assert client.calls[1].json == {"body_json": None, "version": 2}

    def test_get_project_status_update(self):
        client = FakeClient([make_response({"id": 4, "title": "Weekly"})])
        assert do_get_project_status_update(client, 11, 4) == {"id": 4, "title": "Weekly"}
        assert (client.calls[0].method, client.calls[0].path) == (
            "GET",
            "/projects/11/status-updates/4",
        )

    def test_add_status_update_comment(self):
        client = FakeClient([make_response({"id": 9})])
        do_add_status_update_comment(client, 11, 4, BRIEF)
        call = client.calls[0]
        assert (call.method, call.path) == (
            "POST",
            "/projects/11/status-updates/4/comments",
        )
        assert call.json == {"body_json": BRIEF}


class TestDestructiveGates:
    def test_delete_status_update_requires_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_project_status_update(client, 11, 4)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        do_delete_project_status_update(client, 11, 4, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/projects/11/status-updates/4",
        )

    def test_delete_resource_dry_run_previews_without_deleting(self):
        overview = {
            "project_id": 11,
            "resources": [{"id": 3, "label": "Docs", "url": "https://example.com"}],
        }
        client = FakeClient([make_response(overview)])
        preview = do_delete_project_resource(client, 11, 3, dry_run=True)
        assert preview["dry_run"] is True
        assert preview["plan"]["tool"] == "delete_project_resource"
        assert preview["plan"]["target"]["label"] == "Docs"
        assert [call.method for call in client.calls] == ["GET"]

    def test_delete_comment_dry_run_previews_the_comment(self):
        client = FakeClient(
            [
                make_response(
                    {
                        "items": [
                            {
                                "id": 9,
                                "author_id": 2,
                                "parent_comment_id": None,
                                "created_at": "2026-01-01T00:00:00Z",
                            }
                        ]
                    }
                )
            ]
        )
        preview = do_delete_status_update_comment(client, 11, 4, 9, dry_run=True)
        assert preview["plan"]["target"]["author_id"] == 2
        assert [call.method for call in client.calls] == ["GET"]

    def test_delete_resource_unknown_id_is_not_found(self):
        client = FakeClient([make_response({"project_id": 11, "resources": []})])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_project_resource(client, 11, 99, dry_run=True)
        assert caught.value.code == "NOT_FOUND"

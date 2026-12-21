"""Dashboard tools: reads, CRUD, widgets, CSV and destructive gates."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.dashboards import (
    do_clear_default_dashboard,
    do_create_dashboard,
    do_create_dashboard_widget,
    do_delete_dashboard,
    do_delete_dashboard_widget,
    do_export_dashboard_csv,
    do_get_dashboard,
    do_get_dashboard_data,
    do_get_project_dashboard,
    do_list_dashboards,
    do_set_default_dashboard,
    do_update_dashboard,
    do_update_dashboard_widget,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

DASHBOARDS = [
    {"id": 1, "name": "Ops", "sharing": "private"},
    {"id": 2, "name": "Sprint", "sharing": "workspace"},
]


class TestDashboardReads:
    def test_list_slices_the_unpaginated_workspace_list(self):
        client = FakeClient([make_response({"items": DASHBOARDS})])
        result = do_list_dashboards(client, 7, page=2, limit=1)
        assert result["items"] == DASHBOARDS[1:]
        assert result["total_count"] == 2
        assert (client.calls[0].method, client.calls[0].path) == (
            "GET",
            "/workspaces/7/dashboards",
        )

    def test_get_and_data_paths(self):
        detail = {"id": 3, "name": "Ops", "widgets": []}
        data = {"dashboard_id": 3, "widgets": []}
        client = FakeClient([make_response(detail), make_response(data)])
        assert do_get_dashboard(client, 3) == detail
        assert do_get_dashboard_data(client, 3) == data
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/dashboards/3"),
            ("GET", "/dashboards/3/data"),
        ]

    def test_project_dashboard_path(self):
        client = FakeClient([make_response({"dashboard_id": None, "widgets": []})])
        do_get_project_dashboard(client, 11)
        assert (client.calls[0].method, client.calls[0].path) == (
            "GET",
            "/projects/11/dashboard",
        )

    def test_export_csv_returns_the_raw_text(self):
        client = FakeClient([make_response(text="Group,Count\nTodo,2\n")])
        result = do_export_dashboard_csv(client, 3)
        assert result["format"] == "csv"
        assert result["csv"] == "Group,Count\nTodo,2\n"
        assert client.calls[0].params == {"format": "csv"}


class TestDashboardWrites:
    def test_create_posts_optional_fields(self):
        client = FakeClient([make_response({"id": 4, "name": "Sprint"})])
        do_create_dashboard(
            client,
            7,
            "Sprint",
            sharing="workspace",
            filters={"project_ids": [1], "timezone": "UTC"},
        )
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/workspaces/7/dashboards")
        assert call.json == {
            "name": "Sprint",
            "sharing": "workspace",
            "filters": {"project_ids": [1], "timezone": "UTC"},
        }

    def test_update_patches_only_given_fields_and_version(self):
        client = FakeClient([make_response({"id": 4, "version": 2})])
        do_update_dashboard(client, 4, name="Renamed", sharing="private", version=1)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/dashboards/4")
        assert call.json == {"name": "Renamed", "sharing": "private", "version": 1}

    def test_update_rejects_a_no_op(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_dashboard(client, 4)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_update_checks_expected_updated_at(self):
        client = FakeClient([make_response({"id": 4, "updated_at": "2026-01-01T00:00:00Z"})])
        do_update_dashboard(client, 4, name="Renamed", expected_updated_at="2026-01-01T00:00:00Z")
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/dashboards/4"),
            ("PATCH", "/dashboards/4"),
        ]

    def test_delete_requires_confirm_then_deletes(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_dashboard(client, 4)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        do_delete_dashboard(client, 4, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == ("DELETE", "/dashboards/4")

    def test_delete_dry_run_previews_without_deleting(self):
        client = FakeClient(
            [make_response({"id": 4, "name": "Sprint", "sharing": "workspace", "version": 2})]
        )
        preview = do_delete_dashboard(client, 4, dry_run=True)
        assert preview["dry_run"] is True
        plan = preview["plan"]
        assert plan["affected_count"] == 1
        assert plan["target"]["name"] == "Sprint"
        assert plan["plan_token"]
        assert [(call.method, call.path) for call in client.calls] == [("GET", "/dashboards/4")]

    def test_default_subresource(self):
        client = FakeClient(
            [make_response({"id": 4, "is_default": True}), make_response(None, status=204)]
        )
        assert do_set_default_dashboard(client, 4)["is_default"] is True
        assert do_clear_default_dashboard(client, 4) == {"success": True, "status": 204}
        assert [(call.method, call.path) for call in client.calls] == [
            ("PUT", "/dashboards/4/default"),
            ("DELETE", "/dashboards/4/default"),
        ]


class TestWidgetWrites:
    def test_create_posts_kind_config_and_position(self):
        client = FakeClient([make_response({"id": 9, "kind": "count"})])
        do_create_dashboard_widget(
            client,
            4,
            "count",
            title="By status",
            config={"group_by": "status"},
            position=0,
        )
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/dashboards/4/widgets")
        assert call.json == {
            "kind": "count",
            "title": "By status",
            "config": {"group_by": "status"},
            "position": 0,
        }

    def test_update_patches_and_checks_version(self):
        client = FakeClient([make_response({"id": 9, "version": 2})])
        do_update_dashboard_widget(client, 4, 9, config={"interval": "week"}, version=1)
        assert client.calls[0].json == {"config": {"interval": "week"}, "version": 1}

    def test_delete_widget_dry_run_uses_the_data_endpoint(self):
        client = FakeClient(
            [make_response({"widget_id": 9, "kind": "workload", "title": "Workload"})]
        )
        preview = do_delete_dashboard_widget(client, 4, 9, dry_run=True)
        assert preview["plan"]["target"]["title"] == "Workload"
        assert (client.calls[0].method, client.calls[0].path) == (
            "GET",
            "/dashboards/4/widgets/9/data",
        )

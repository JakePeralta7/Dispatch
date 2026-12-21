"""Workload tools: reads, settings, capacities and destructive gate."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.workload import (
    do_clear_workload_capacity,
    do_get_project_workload,
    do_get_workload_settings,
    do_get_workspace_workload,
    do_list_workload_capacities,
    do_set_workload_capacity,
    do_update_workload_settings,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

CAPACITIES = [
    {
        "workspace_id": 7,
        "user_id": 3,
        "username": "ann",
        "display_name": "Ann",
        "weekly_capacity": 24,
        "override_weekly_capacity": 24,
        "is_override": True,
        "version": 2,
        "updated_at": "2026-01-01T00:00:00Z",
    }
]


class TestWorkloadReads:
    def test_workspace_workload_passes_filters(self):
        client = FakeClient([make_response({"scope": "workspace", "rows": []})])
        result = do_get_workspace_workload(
            client,
            7,
            project_ids=[1, 2],
            status_ids=[4],
            assignee_ids=[3],
            priority=["high"],
            granularity="month",
            date_from="2026-01-01",
            date_to="2026-01-31",
            include_subtasks=True,
            include_unassigned=False,
            timezone="Europe/Berlin",
        )
        assert result["scope"] == "workspace"
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7/workload")
        assert call.params == {
            "granularity": "month",
            "timezone": "Europe/Berlin",
            "include_subtasks": True,
            "include_unassigned": False,
            "project_ids": [1, 2],
            "status_ids": [4],
            "assignee_ids": [3],
            "priority": ["high"],
            "date_from": "2026-01-01",
            "date_to": "2026-01-31",
        }

    def test_project_workload_path(self):
        client = FakeClient([make_response({"scope": "project", "rows": []})])
        do_get_project_workload(client, 11, granularity="week")
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/workload")
        assert call.params == {
            "granularity": "week",
            "timezone": "UTC",
            "include_subtasks": False,
            "include_unassigned": True,
        }

    def test_settings_and_capacities_paths(self):
        client = FakeClient(
            [
                make_response({"workspace_id": 7, "estimate_unit": "points"}),
                make_response({"items": CAPACITIES}),
            ]
        )
        assert do_get_workload_settings(client, 7)["estimate_unit"] == "points"
        listed = do_list_workload_capacities(client, 7, page=1, limit=10)
        assert listed["items"] == CAPACITIES
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/workspaces/7/workload/settings"),
            ("GET", "/workspaces/7/workload/capacities"),
        ]


class TestWorkloadWrites:
    def test_update_settings_patches_only_given_fields(self):
        client = FakeClient([make_response({"workspace_id": 7, "version": 2})])
        do_update_workload_settings(
            client, 7, estimate_unit="hours", default_weekly_capacity=32, version=1
        )
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/workspaces/7/workload/settings")
        assert call.json == {
            "estimate_unit": "hours",
            "default_weekly_capacity": 32,
            "version": 1,
        }

    def test_update_settings_rejects_no_op(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_workload_settings(client, 7)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_update_settings_checks_expected_updated_at(self):
        client = FakeClient(
            [make_response({"workspace_id": 7, "updated_at": "2026-01-01T00:00:00Z"})]
        )
        do_update_workload_settings(
            client, 7, estimate_unit="hours", expected_updated_at="2026-01-01T00:00:00Z"
        )
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/workspaces/7/workload/settings"),
            ("PATCH", "/workspaces/7/workload/settings"),
        ]

    def test_set_capacity_put_with_optional_version(self):
        client = FakeClient([make_response(CAPACITIES[0])])
        do_set_workload_capacity(client, 7, 3, 24, version=1)
        call = client.calls[0]
        assert (call.method, call.path) == (
            "PUT",
            "/workspaces/7/workload/capacities/3",
        )
        assert call.json == {"weekly_capacity": 24, "version": 1}

    def test_clear_capacity_requires_confirm_then_deletes(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_clear_workload_capacity(client, 7, 3)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        result = do_clear_workload_capacity(client, 7, 3, version=2, confirm=True)
        assert result == {"deleted": True, "status": 204}
        call = client.calls[0]
        assert (call.method, call.path) == (
            "DELETE",
            "/workspaces/7/workload/capacities/3",
        )
        assert call.params == {"version": 2}

    def test_clear_capacity_dry_run_uses_capacity_list(self):
        client = FakeClient([make_response({"items": CAPACITIES})])
        preview = do_clear_workload_capacity(client, 7, 3, version=2, dry_run=True)
        assert preview["dry_run"] is True
        plan = preview["plan"]
        assert plan["tool"] == "clear_workload_capacity"
        assert plan["target"]["weekly_capacity"] == 24
        assert plan["plan_token"]
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/workspaces/7/workload/capacities")
        ]

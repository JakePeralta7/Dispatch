"""Workload resource and registry wiring."""

from __future__ import annotations

import json

from pydantic import SecretStr

from dispatch_client.client import DispatchClient
from dispatch_client.models import WorkloadCapacityPut, WorkloadSettingPatch
from dispatch_client.testing import FakeTransport, make_response

BASE_URL = "https://dispatch.example.com/api/v1"
TOKEN = SecretStr("secret")

WORKLOAD = {
    "scope": "workspace",
    "workspace_id": 7,
    "project_id": None,
    "granularity": "week",
    "date_from": "2026-03-02",
    "date_to": "2026-03-08",
    "estimate_unit": "points",
    "default_weekly_capacity": 40,
    "can_manage": False,
    "filters": {
        "project_ids": [],
        "status_ids": [],
        "assignee_ids": [],
        "priority": [],
        "include_subtasks": False,
        "include_unassigned": True,
        "timezone": "UTC",
    },
    "rows": [],
    "rows_truncated": False,
    "estimate_total": 0,
    "open_tasks": 0,
    "generated_at": "2026-01-01T00:00:00Z",
}
SETTINGS = {
    "workspace_id": 7,
    "estimate_unit": "points",
    "default_weekly_capacity": 40,
    "version": 1,
    "updated_at": "2026-01-01T00:00:00Z",
}
CAPACITY = {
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


def _client(transport: FakeTransport) -> DispatchClient:
    return DispatchClient(
        "https://dispatch.example.com",
        TOKEN,
        transport=transport,
        allow_private_network=True,
    )


def test_workload_reads_and_query_filters() -> None:
    transport = FakeTransport(
        [
            make_response(200, WORKLOAD),
            make_response(200, {**WORKLOAD, "scope": "project", "project_id": 11}),
            make_response(200, SETTINGS),
            make_response(200, {"items": [CAPACITY]}),
        ]
    )
    client = _client(transport)
    workspace_result = client.workload.workspace(
        7,
        granularity="week",
        project_ids=[1, 2],
        priority=["high"],
        date_from="2026-03-02",
        date_to="2026-03-08",
    )
    assert workspace_result.data.workspace_id == 7
    assert client.workload.project(11, granularity="month").data.project_id == 11
    assert client.workload.get_settings(7).data.estimate_unit == "points"
    assert client.workload.list_capacities(7).data.items[0].user_id == 3
    urls = [request.url for request in transport.requests]
    assert urls[0].startswith(f"{BASE_URL}/workspaces/7/workload?")
    assert "granularity=week" in urls[0]
    assert "project_ids=1" in urls[0] and "project_ids=2" in urls[0]
    assert "priority=high" in urls[0]
    assert "date_from=2026-03-02" in urls[0]
    assert urls[1].startswith(f"{BASE_URL}/projects/11/workload?")
    assert urls[2] == f"{BASE_URL}/workspaces/7/workload/settings"
    assert urls[3] == f"{BASE_URL}/workspaces/7/workload/capacities"


def test_workload_writes_and_delete_version() -> None:
    transport = FakeTransport(
        [
            make_response(200, {**SETTINGS, "estimate_unit": "hours", "version": 2}),
            make_response(200, CAPACITY),
            make_response(204),
        ]
    )
    client = _client(transport)
    updated = client.workload.update_settings(
        7, WorkloadSettingPatch(estimate_unit="hours", version=1)
    )
    assert updated.data.version == 2
    set_result = client.workload.set_capacity(
        7, 3, WorkloadCapacityPut(weekly_capacity=24, version=1)
    )
    assert set_result.data.weekly_capacity == 24
    cleared = client.workload.clear_capacity(7, 3, version=2)
    assert cleared.data is None
    requests = transport.requests
    assert (requests[0].method, requests[0].url) == (
        "PATCH",
        f"{BASE_URL}/workspaces/7/workload/settings",
    )
    assert json.loads(requests[0].content) == {"estimate_unit": "hours", "version": 1}
    assert (requests[1].method, requests[1].url) == (
        "PUT",
        f"{BASE_URL}/workspaces/7/workload/capacities/3",
    )
    assert json.loads(requests[1].content) == {"weekly_capacity": 24, "version": 1}
    assert (requests[2].method, requests[2].url) == (
        "DELETE",
        f"{BASE_URL}/workspaces/7/workload/capacities/3?version=2",
    )

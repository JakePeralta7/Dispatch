"""Time tracking MCP tools: paths, schemas, dry-run gate and fencing."""

from __future__ import annotations

import asyncio

import pytest

from dispatch_mcp import helpers, runtime
from dispatch_mcp.helpers.time_tracking import (
    do_approve_timesheet,
    do_create_time_entry,
    do_delete_time_entry,
    do_export_project_time_csv,
    do_export_timesheet_csv,
    do_get_running_timer,
    do_get_task_time_summary,
    do_get_time_entry,
    do_get_timesheet,
    do_list_time_entries,
    do_list_timesheets,
    do_reject_timesheet,
    do_start_timer,
    do_stop_time_entry,
    do_stop_timer,
    do_submit_timesheet,
    do_update_time_entry,
    do_withdraw_timesheet,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

ENTRY = {
    "id": 9,
    "task_id": 5,
    "user_id": 3,
    "work_date": "2026-03-02",
    "duration_seconds": 3600,
    "description": "Work",
    "billable": True,
    "version": 2,
    "can_edit": True,
    "updated_at": "2026-03-02T10:00:00Z",
}


class TestTimeReads:
    def test_list_entries_maps_filters_and_uses_offset_paging(self):
        client = FakeClient([make_response({"items": [ENTRY]})])
        result = do_list_time_entries(
            client,
            task_id=5,
            project_id=11,
            from_date="2026-03-01",
            to_date="2026-03-31",
            running=True,
            billable=False,
            page=2,
            limit=10,
        )
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/time-entries")
        assert call.params == {
            "task_id": 5,
            "project_id": 11,
            "from_date": "2026-03-01",
            "to_date": "2026-03-31",
            "running": True,
            "billable": False,
            "offset": 10,
            "limit": 11,
        }
        assert result["items"] == [ENTRY]

    def test_single_reads_hit_expected_paths(self):
        client = FakeClient(
            [
                make_response(ENTRY),
                make_response({"task_id": 5, "total_seconds": 3600}),
                make_response({"entry": None}),
                make_response({"items": []}),
                make_response({"workspace_id": 7, "status": "draft"}),
            ]
        )
        assert do_get_time_entry(client, 9) == ENTRY
        assert do_get_task_time_summary(client, 5)["total_seconds"] == 3600
        assert do_get_running_timer(client) == {"entry": None}
        do_list_timesheets(client, 7, status="submitted", page=1, limit=5)
        do_get_timesheet(client, 7, 3, "2026-03-02")
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/time-entries/9"),
            ("GET", "/tasks/5/time-summary"),
            ("GET", "/timer"),
            ("GET", "/workspaces/7/timesheets"),
            ("GET", "/workspaces/7/timesheets/3/2026-03-02"),
        ]
        assert client.calls[3].params == {"status": "submitted", "offset": 0, "limit": 6}

    def test_csv_exports_return_raw_text(self):
        client = FakeClient(
            [
                make_response(text="work_date,user\n"),
                make_response(text="work_date,user\n"),
            ]
        )
        sheet = do_export_timesheet_csv(client, 7, 3, "2026-03-02")
        assert sheet["csv"] == "work_date,user\n"
        assert client.calls[0].params == {"format": "csv"}
        project = do_export_project_time_csv(
            client, 11, from_date="2026-03-01", to_date="2026-03-31"
        )
        assert project["format"] == "csv"
        assert client.calls[1].params == {
            "format": "csv",
            "from_date": "2026-03-01",
            "to_date": "2026-03-31",
        }


class TestTimeWrites:
    def test_create_entry_posts_body_and_replays_idempotency_key(self):
        client = FakeClient([make_response(ENTRY)])
        do_create_time_entry(client, 5, "2026-03-02", 3600, "Work", idempotency_key="k-1")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/tasks/5/time-entries")
        assert call.json == {
            "work_date": "2026-03-02",
            "duration_seconds": 3600,
            "description": "Work",
            "billable": True,
        }
        replay = FakeClient([])
        runtime.set_read_only(False)
        result = do_create_time_entry(replay, 5, "2026-03-02", 3600, "Work", idempotency_key="k-1")
        assert result == {**ENTRY, "idempotency_replayed": True}
        assert replay.calls == []

    def test_timer_start_and_stops(self):
        client = FakeClient(
            [
                make_response(ENTRY),
                make_response(ENTRY),
                make_response(ENTRY),
            ]
        )
        do_start_timer(client, 5, work_date="2026-03-02")
        do_stop_timer(client, version=1)
        do_stop_time_entry(client, 9, version=2, description="done")
        assert [(call.method, call.path) for call in client.calls] == [
            ("POST", "/tasks/5/timer/start"),
            ("POST", "/timer/stop"),
            ("POST", "/time-entries/9/stop"),
        ]
        assert client.calls[0].json == {"work_date": "2026-03-02", "billable": True}
        assert client.calls[1].json == {"version": 1}
        assert client.calls[2].json == {"version": 2, "description": "done"}

    def test_update_requires_mutable_field_and_sends_version(self):
        client = FakeClient([make_response({**ENTRY, "version": 3})])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_time_entry(client, 9, 2)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []
        do_update_time_entry(client, 9, 2, duration_seconds=1800)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/time-entries/9")
        assert call.json == {"version": 2, "duration_seconds": 1800}

    def test_update_can_clear_description_or_change_billable(self):
        client = FakeClient(
            [
                make_response({**ENTRY, "description": None, "version": 3}),
                make_response({**ENTRY, "billable": False, "version": 3}),
            ]
        )
        do_update_time_entry(client, 9, 2, clear_description=True)
        assert client.calls[0].json == {"version": 2, "description": None}
        do_update_time_entry(client, 9, 2, billable=False)
        assert client.calls[1].json == {"version": 2, "billable": False}
        with pytest.raises(DispatchMcpError) as caught:
            do_update_time_entry(client, 9, 2, description="x", clear_description=True)
        assert caught.value.code == "INVALID_INPUT"

    def test_delete_entry_requires_confirm_and_supports_dry_run_token(self):
        client = FakeClient([make_response(ENTRY)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_time_entry(client, 9)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        preview = do_delete_time_entry(client, 9, dry_run=True)
        assert preview["deleted"] is False
        assert preview["plan"]["target"]["id"] == 9
        token = preview["plan"]["plan_token"]
        client2 = FakeClient([make_response(ENTRY), make_response(None, status=204)])
        result = do_delete_time_entry(client2, 9, version=2, confirm=True, plan_token=token)
        assert result == {"deleted": True, "status": 204}
        assert client2.calls[-1].method == "DELETE"
        assert client2.calls[-1].path == "/time-entries/9"
        assert client2.calls[-1].params == {"version": 2}

    def test_timesheet_actions(self):
        client = FakeClient(
            [
                make_response({"status": "submitted"}),
                make_response({"status": "draft"}),
                make_response({"status": "approved"}),
                make_response({"status": "rejected", "review_note": "fix"}),
            ]
        )
        assert do_submit_timesheet(client, 7, 3, "2026-03-02", 2)["status"] == "submitted"
        assert do_withdraw_timesheet(client, 7, 3, "2026-03-02", 3)["status"] == "draft"
        assert do_approve_timesheet(client, 7, 3, "2026-03-02", 4, "ok")["status"] == "approved"
        assert do_reject_timesheet(client, 7, 3, "2026-03-02", 5, "fix")["status"] == "rejected"
        assert [(call.method, call.path) for call in client.calls] == [
            ("POST", "/workspaces/7/timesheets/3/2026-03-02/submit"),
            ("POST", "/workspaces/7/timesheets/3/2026-03-02/withdraw"),
            ("POST", "/workspaces/7/timesheets/3/2026-03-02/approve"),
            ("POST", "/workspaces/7/timesheets/3/2026-03-02/reject"),
        ]
        assert client.calls[0].json == {"version": 2}
        assert client.calls[1].json == {"version": 3}
        assert client.calls[2].json == {"version": 4, "note": "ok"}
        assert client.calls[3].json == {"version": 5, "note": "fix"}

    def test_schemas_are_strict_and_delete_has_dry_run_parameters(self):
        helpers.register_writes()
        tools = {tool.name: tool for tool in asyncio.run(runtime.mcp.list_tools())}
        for name in (
            "list_time_entries",
            "create_time_entry",
            "start_timer",
            "delete_time_entry",
            "approve_timesheet",
        ):
            schema = tools[name].input_schema
            assert schema["additionalProperties"] is False
        props = tools["delete_time_entry"].input_schema["properties"]
        assert {"confirm", "dry_run", "plan_token"} <= set(props)
        assert tools["get_running_timer"].annotations.read_only_hint is True

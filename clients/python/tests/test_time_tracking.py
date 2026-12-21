"""Time tracking resource: typed wrappers over registered operations."""

from __future__ import annotations

import json

from pydantic import SecretStr

from dispatch_client import DispatchClient
from dispatch_client.models import (
    TimeEntryCreate,
    TimeEntryPatch,
    TimerStart,
    TimesheetAction,
    TimesheetReview,
)
from dispatch_client.testing import FakeTransport, make_response

BASE = "https://dispatch.example.com"
TOKEN = SecretStr("super-secret-token")

ENTRY = {
    "id": 9,
    "workspace_id": 1,
    "project_id": 1,
    "task_id": 5,
    "user_id": 3,
    "work_date": "2026-03-02",
    "description": "Work",
    "billable": True,
    "started_at": None,
    "ended_at": None,
    "duration_seconds": 3600,
    "is_running": False,
    "version": 1,
    "can_edit": True,
    "created_at": "2026-03-02T00:00:00Z",
    "updated_at": "2026-03-02T00:00:00Z",
}
SHEET = {
    "workspace_id": 1,
    "user_id": 3,
    "user_display_name": "Member Time",
    "week_start": "2026-03-02",
    "week_end": "2026-03-08",
    "status": "submitted",
    "version": 1,
    "submitted_at": "2026-03-03T00:00:00Z",
    "reviewed_by_id": None,
    "reviewed_by_display_name": None,
    "reviewed_at": None,
    "review_note": None,
    "total_seconds": 3600,
    "entry_count": 1,
    "entries": [ENTRY],
    "can_submit": False,
    "can_withdraw": True,
    "can_review": False,
    "created_at": "2026-03-03T00:00:00Z",
    "updated_at": "2026-03-03T00:00:00Z",
}


def test_entry_and_timer_resource_calls():
    transport = FakeTransport(
        [
            make_response(201, ENTRY),
            make_response(200, {**ENTRY, "version": 2}),
            make_response(204),
            make_response(200, ENTRY),
        ]
    )
    client = DispatchClient(BASE, TOKEN, transport=transport)
    entry = client.time_tracking.create_entry(
        5, TimeEntryCreate(work_date="2026-03-02", duration_seconds=3600, description="Work")
    )
    assert entry.data.id == 9
    updated = client.time_tracking.update_entry(9, TimeEntryPatch(duration_seconds=1800, version=1))
    assert updated.data.version == 2
    client.time_tracking.delete_entry(9, version=2)
    client.time_tracking.start_timer(5, TimerStart(work_date="2026-03-02"))
    requests = transport.requests
    assert (requests[0].method, requests[0].url) == (
        "POST",
        BASE + "/api/v1/tasks/5/time-entries",
    )
    assert (requests[1].method, requests[1].url) == (
        "PATCH",
        BASE + "/api/v1/time-entries/9",
    )
    assert json.loads(requests[1].content or b"{}") == {
        "duration_seconds": 1800,
        "version": 1,
    }
    assert (requests[2].method, requests[2].url) == (
        "DELETE",
        BASE + "/api/v1/time-entries/9?version=2",
    )
    assert (requests[3].method, requests[3].url) == (
        "POST",
        BASE + "/api/v1/tasks/5/timer/start",
    )


def test_timesheet_resource_calls():
    transport = FakeTransport(
        [
            make_response(200, SHEET),
            make_response(200, {**SHEET, "version": 2}),
            make_response(200, {**SHEET, "status": "approved", "version": 3}),
        ]
    )
    client = DispatchClient(BASE, TOKEN, transport=transport)
    sheet = client.time_tracking.get_timesheet(1, 3, "2026-03-02")
    assert sheet.data.status == "submitted"
    client.time_tracking.withdraw_timesheet(1, 3, "2026-03-02", TimesheetAction(version=1))
    client.time_tracking.approve_timesheet(
        1, 3, "2026-03-02", TimesheetReview(version=2, note="ok")
    )
    assert [r.url for r in transport.requests] == [
        BASE + "/api/v1/workspaces/1/timesheets/3/2026-03-02",
        BASE + "/api/v1/workspaces/1/timesheets/3/2026-03-02/withdraw",
        BASE + "/api/v1/workspaces/1/timesheets/3/2026-03-02/approve",
    ]
    assert json.loads(transport.requests[2].content or b"{}") == {
        "version": 2,
        "note": "ok",
    }

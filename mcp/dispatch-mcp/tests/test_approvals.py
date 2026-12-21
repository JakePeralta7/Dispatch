"""Approval tools (EAB-103): request/decide/cancel payloads and reads."""

from __future__ import annotations

from dispatch_mcp import runtime
from dispatch_mcp.helpers.tasks import (
    do_cancel_task_approval,
    do_decide_task_approval,
    do_request_task_approval,
    get_task_approval,
    list_approvals,
)
from tests.fakes import FakeClient, make_response


def test_request_posts_the_versioned_approver_set() -> None:
    client = FakeClient([make_response({"task_id": 1, "state": "pending", "version": 2})])
    result = do_request_task_approval(client, 1, [7, 8], 1, policy="all", note="Please sign off")
    call = client.calls[0]
    assert (call.method, call.path) == ("POST", "/tasks/1/approval/request")
    assert call.json == {
        "approver_ids": [7, 8],
        "policy": "all",
        "note": "Please sign off",
        "expected_version": 1,
    }
    assert result["state"] == "pending"


def test_decide_and_cancel_send_the_task_version() -> None:
    client = FakeClient(
        [
            make_response({"task_id": 1, "state": "approved", "version": 3}),
            make_response({"task_id": 1, "state": "cancelled", "version": 4}),
        ]
    )
    decided = do_decide_task_approval(client, 1, "approved", 2, note="LGTM")
    cancelled = do_cancel_task_approval(client, 1, 3, note="Superseded")
    assert (client.calls[0].method, client.calls[0].path) == ("POST", "/tasks/1/approval/decide")
    assert client.calls[0].json == {
        "decision": "approved",
        "note": "LGTM",
        "expected_version": 2,
    }
    assert (client.calls[1].method, client.calls[1].path) == ("POST", "/tasks/1/approval/cancel")
    assert client.calls[1].json == {"note": "Superseded", "expected_version": 3}
    assert decided["state"] == "approved"
    assert cancelled["state"] == "cancelled"


def test_reads_get_one_and_list_with_filters() -> None:
    client = FakeClient(
        [
            make_response({"task_id": 1, "state": "pending", "version": 2}),
            make_response({"items": [{"task_id": 1, "state": "pending"}]}),
        ]
    )
    runtime.set_client(client)
    approval = get_task_approval(1)
    listed = list_approvals(state="pending", approver_me=True, project_id=3)
    assert approval["state"] == "pending"
    assert (client.calls[0].method, client.calls[0].path) == ("GET", "/tasks/1/approval")
    assert client.calls[1].params == {
        "state": "pending",
        "approver_id": "me",
        "project_id": 3,
        "offset": 0,
        "limit": 51,
    }
    assert listed["items"][0]["task_id"] == 1

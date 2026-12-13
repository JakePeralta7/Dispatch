"""Workspace read tools (list/get/members; unpaginated server-side)."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.workspaces import (
    do_get_workspace,
    do_list_workspace_members,
    do_list_workspaces,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

WORKSPACES = [
    {"id": 1, "name": "Ops", "slug": "ops"},
    {"id": 2, "name": "Eng", "slug": "eng"},
    {"id": 3, "name": "QA", "slug": "qa"},
]


class TestListWorkspaces:
    def test_first_page_sliced_locally_without_pagination_params(self):
        client = FakeClient([make_response({"items": WORKSPACES})])
        result = do_list_workspaces(client, page=1, limit=2)
        assert result["items"] == WORKSPACES[:2]
        assert result["total_count"] == 3
        assert result["returned_count"] == 2
        assert result["has_more"] is True
        assert result["next_page"] == 2
        assert result["query_id"]
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces")
        # GET /workspaces accepts no page/limit; none may be sent.
        assert call.params is None

    def test_second_page_has_no_more(self):
        client = FakeClient([make_response({"items": WORKSPACES})])
        result = do_list_workspaces(client, page=2, limit=2)
        assert result["items"] == WORKSPACES[2:]
        assert result["total_count"] == 3
        assert result["has_more"] is False
        assert result["next_page"] is None

    def test_invalid_page_fails_before_any_request(self):
        client = FakeClient()
        with pytest.raises(DispatchMcpError) as caught:
            do_list_workspaces(client, page=0)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []


class TestGetWorkspace:
    def test_path(self):
        client = FakeClient([make_response({"id": 7, "name": "Ops"})])
        assert do_get_workspace(client, 7) == {"id": 7, "name": "Ops"}
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7")


class TestListWorkspaceMembers:
    def test_path_and_envelope(self):
        members = [{"user_id": 1, "username": "ada", "role": "owner"}]
        client = FakeClient([make_response({"items": members})])
        result = do_list_workspace_members(client, 7)
        assert result["items"] == members
        assert result["total_count"] == 1
        assert result["has_more"] is False
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7/members")
        assert call.params is None

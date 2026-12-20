"""Workspace read tools (list/get/members; limit/offset server-side)."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.workspaces import (
    do_add_workspace_member,
    do_create_workspace,
    do_delete_workspace,
    do_get_workspace,
    do_list_workspace_members,
    do_list_workspaces,
    do_remove_workspace_member,
    do_update_workspace,
    do_update_workspace_member,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

WORKSPACES = [
    {"id": 1, "name": "Ops", "slug": "ops"},
    {"id": 2, "name": "Eng", "slug": "eng"},
    {"id": 3, "name": "QA", "slug": "qa"},
]


class TestListWorkspaces:
    def test_first_page_sends_offset_and_probe_limit(self):
        client = FakeClient([make_response({"items": WORKSPACES})])
        result = do_list_workspaces(client, page=1, limit=2)
        assert result["items"] == WORKSPACES[:2]
        assert result["total_count"] is None
        assert result["returned_count"] == 2
        assert result["has_more"] is True
        assert result["next_page"] == 2
        assert result["query_id"]
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces")
        assert call.params == {"offset": 0, "limit": 3}

    def test_second_page_has_no_more(self):
        client = FakeClient([make_response({"items": WORKSPACES[2:]})])
        result = do_list_workspaces(client, page=2, limit=2)
        assert result["items"] == WORKSPACES[2:]
        assert result["total_count"] is None
        assert result["has_more"] is False
        assert result["next_page"] is None
        assert client.calls[0].params == {"offset": 2, "limit": 3}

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
        assert result["total_count"] is None
        assert result["has_more"] is False
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7/members")
        assert call.params == {"offset": 0, "limit": 51}


class TestCreateWorkspace:
    def test_posts_name_and_omits_none_optionals(self):
        client = FakeClient([make_response({"id": 9, "name": "Ops"})])
        assert do_create_workspace(client, "Ops") == {"id": 9, "name": "Ops"}
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/workspaces")
        assert call.json == {"name": "Ops"}

    def test_includes_slug_and_description_when_given(self):
        client = FakeClient([make_response({"id": 9})])
        do_create_workspace(client, "Ops", slug="ops", description="team")
        assert client.calls[0].json == {"name": "Ops", "slug": "ops", "description": "team"}


class TestUpdateWorkspace:
    def test_patches_only_given_fields(self):
        client = FakeClient([make_response({"id": 7, "name": "New"})])
        do_update_workspace(client, 7, name="New")
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/workspaces/7")
        assert call.json == {"name": "New"}


class TestDeleteWorkspace:
    def test_requires_confirm_before_any_request(self):
        client = FakeClient()
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_workspace(client, 7)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert "confirm=true" in str(caught.value)
        assert client.calls == []

    def test_deletes_with_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        assert do_delete_workspace(client, 7, confirm=True) == {"deleted": True, "status": 204}
        call = client.calls[0]
        assert (call.method, call.path) == ("DELETE", "/workspaces/7")


class TestWorkspaceMembersWrite:
    def test_add_member_posts_user_and_role(self):
        client = FakeClient([make_response({"user_id": 3, "role": "member"})])
        do_add_workspace_member(client, 7, 3, "member")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/workspaces/7/members")
        assert call.json == {"user_id": 3, "role": "member"}

    def test_update_member_patches_role(self):
        client = FakeClient([make_response({"user_id": 3, "role": "admin"})])
        do_update_workspace_member(client, 7, 3, "admin")
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/workspaces/7/members/3")
        assert call.json == {"role": "admin"}

    def test_remove_member_requires_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError):
            do_remove_workspace_member(client, 7, 3)
        assert client.calls == []
        assert do_remove_workspace_member(client, 7, 3, confirm=True) == {
            "deleted": True,
            "status": 204,
        }
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/workspaces/7/members/3",
        )

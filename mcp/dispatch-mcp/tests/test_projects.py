"""Project read tools (list/get/members; unpaginated server-side)."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.projects import (
    do_add_project_member,
    do_archive_project,
    do_create_project,
    do_delete_project,
    do_get_project,
    do_list_project_members,
    do_list_projects,
    do_remove_project_member,
    do_update_project,
    do_update_project_member,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

PROJECTS = [
    {"id": 11, "workspace_id": 7, "name": "Dispatch", "key_prefix": "DSP"},
    {"id": 12, "workspace_id": 8, "name": "Website", "key_prefix": "WEB"},
]


class TestListProjects:
    def test_without_workspace_uses_all_projects_route(self):
        client = FakeClient([make_response({"items": PROJECTS})])
        result = do_list_projects(client)
        assert result["items"] == PROJECTS
        assert result["total_count"] == 2
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects")
        assert call.params is None

    def test_with_workspace_uses_workspace_scoped_route(self):
        client = FakeClient([make_response({"items": PROJECTS[:1]})])
        result = do_list_projects(client, workspace_id=7)
        assert result["items"] == PROJECTS[:1]
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7/projects")
        assert call.params is None

    def test_pagination_is_sliced_locally(self):
        client = FakeClient([make_response({"items": PROJECTS})])
        result = do_list_projects(client, page=2, limit=1)
        assert result["items"] == PROJECTS[1:]
        assert result["total_count"] == 2
        assert result["has_more"] is False
        assert result["next_page"] is None


class TestGetProject:
    def test_path(self):
        client = FakeClient([make_response({"id": 11, "name": "Dispatch"})])
        assert do_get_project(client, 11) == {"id": 11, "name": "Dispatch"}
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11")


class TestListProjectMembers:
    def test_path_and_envelope(self):
        members = [{"user_id": 1, "username": "ada", "role": "owner"}]
        client = FakeClient([make_response({"items": members})])
        result = do_list_project_members(client, 11)
        assert result["items"] == members
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/members")
        assert call.params == {"offset": 0, "limit": 21}


class TestCreateProject:
    def test_posts_to_workspace_route_and_omits_none_optionals(self):
        client = FakeClient([make_response({"id": 11, "name": "Dispatch"})])
        do_create_project(client, 7, "Dispatch", "DSP")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/workspaces/7/projects")
        assert call.json == {"name": "Dispatch", "key_prefix": "DSP"}

    def test_includes_slug_and_description_when_given(self):
        client = FakeClient([make_response({"id": 11})])
        do_create_project(client, 7, "Dispatch", "DSP", slug="dispatch", description="d")
        assert client.calls[0].json == {
            "name": "Dispatch",
            "key_prefix": "DSP",
            "slug": "dispatch",
            "description": "d",
        }


class TestUpdateAndArchiveProject:
    def test_patch_omits_none_but_keeps_false(self):
        client = FakeClient([make_response({"id": 11, "is_archived": False})])
        do_update_project(client, 11, is_archived=False)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/projects/11")
        assert call.json == {"is_archived": False}

    def test_dependency_policy_passes_through(self):
        client = FakeClient([make_response({"id": 11})])
        do_update_project(client, 11, dependency_enforcement="block")
        assert client.calls[0].json == {"dependency_enforcement": "block"}

    def test_archive_posts_to_archive_route(self):
        client = FakeClient([make_response({"id": 11, "is_archived": True})])
        assert do_archive_project(client, 11)["is_archived"] is True
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/11/archive")
        assert call.json is None


class TestDeleteProject:
    def test_requires_confirm_before_any_request(self):
        client = FakeClient()
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_project(client, 11)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []

    def test_deletes_with_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        assert do_delete_project(client, 11, confirm=True) == {"deleted": True, "status": 204}
        assert (client.calls[0].method, client.calls[0].path) == ("DELETE", "/projects/11")


class TestProjectMembersWrite:
    def test_add_member(self):
        client = FakeClient([make_response({"user_id": 3, "role": "admin"})])
        do_add_project_member(client, 11, 3, "admin")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/11/members")
        assert call.json == {"user_id": 3, "role": "admin"}

    def test_update_member(self):
        client = FakeClient([make_response({"user_id": 3, "role": "viewer"})])
        do_update_project_member(client, 11, 3, "viewer")
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/projects/11/members/3")
        assert call.json == {"role": "viewer"}

    def test_remove_member_requires_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError):
            do_remove_project_member(client, 11, 3)
        assert client.calls == []
        do_remove_project_member(client, 11, 3, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/projects/11/members/3",
        )

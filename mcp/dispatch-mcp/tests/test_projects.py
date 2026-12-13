"""Project read tools (list/get/members; unpaginated server-side)."""

from __future__ import annotations

from dispatch_mcp.helpers.projects import (
    do_get_project,
    do_list_project_members,
    do_list_projects,
)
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
        assert call.params is None

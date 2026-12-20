"""Board and status read tools (project-scoped, limit/offset server-side)."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.boards import (
    do_create_board,
    do_delete_board,
    do_list_boards,
    do_update_board,
)
from dispatch_mcp.helpers.statuses import (
    do_create_status,
    do_delete_status,
    do_list_statuses,
    do_update_status,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

BOARDS = [
    {"id": 21, "project_id": 11, "name": "Board", "is_default": True},
    {"id": 22, "project_id": 11, "name": "Triage", "is_default": False},
]

STATUSES = [
    {"id": 31, "project_id": 11, "name": "Todo", "category": "todo"},
    {"id": 32, "project_id": 11, "name": "Done", "category": "done"},
]


class TestListBoards:
    def test_path_and_envelope(self):
        client = FakeClient([make_response({"items": BOARDS})])
        result = do_list_boards(client, 11)
        assert result["items"] == BOARDS
        assert result["total_count"] is None
        assert result["has_more"] is False
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/boards")
        assert call.params == {"offset": 0, "limit": 51}

    def test_pagination_sends_offset_and_probe_limit(self):
        client = FakeClient([make_response({"items": BOARDS})])
        result = do_list_boards(client, 11, page=1, limit=1)
        assert result["items"] == BOARDS[:1]
        assert result["has_more"] is True
        assert result["next_page"] == 2
        assert client.calls[0].params == {"offset": 0, "limit": 2}


class TestListStatuses:
    def test_path_and_envelope(self):
        client = FakeClient([make_response({"items": STATUSES})])
        result = do_list_statuses(client, 11)
        assert result["items"] == STATUSES
        assert result["total_count"] is None
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/statuses")
        assert call.params == {"offset": 0, "limit": 51}


class TestCreateBoard:
    def test_posts_name_only_by_default(self):
        client = FakeClient([make_response({"id": 23, "name": "Triage"})])
        do_create_board(client, 11, "Triage")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/11/boards")
        assert call.json == {"name": "Triage"}

    def test_includes_is_default_when_given(self):
        client = FakeClient([make_response({"id": 23})])
        do_create_board(client, 11, "Triage", is_default=True)
        assert client.calls[0].json == {"name": "Triage", "is_default": True}


class TestUpdateBoard:
    def test_patches_only_given_fields(self):
        client = FakeClient([make_response({"id": 22, "name": "New"})])
        do_update_board(client, 11, 22, name="New")
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/projects/11/boards/22")
        assert call.json == {"name": "New"}


class TestDeleteBoard:
    def test_requires_confirm_then_deletes(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_board(client, 11, 22)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        assert do_delete_board(client, 11, 22, confirm=True) == {
            "deleted": True,
            "status": 204,
        }
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/projects/11/boards/22",
        )


class TestCreateStatus:
    def test_posts_required_fields_only(self):
        client = FakeClient([make_response({"id": 33, "name": "Review"})])
        do_create_status(client, 11, "Review", "in_progress")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/11/statuses")
        assert call.json == {"name": "Review", "category": "in_progress"}

    def test_includes_optionals_when_given(self):
        client = FakeClient([make_response({"id": 33})])
        do_create_status(client, 11, "Review", "todo", color="#f00", wip_limit=3, is_default=False)
        assert client.calls[0].json == {
            "name": "Review",
            "category": "todo",
            "color": "#f00",
            "wip_limit": 3,
            "is_default": False,
        }


class TestUpdateStatus:
    def test_patches_fields_and_anchors_omitting_none(self):
        client = FakeClient([make_response({"id": 31})])
        do_update_status(client, 11, 31, name="Backlog", after_status_id=32)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/projects/11/statuses/31")
        assert call.json == {"name": "Backlog", "after_status_id": 32}


class TestDeleteStatus:
    def test_requires_confirm_then_deletes(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError):
            do_delete_status(client, 11, 31)
        assert client.calls == []
        do_delete_status(client, 11, 31, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/projects/11/statuses/31",
        )

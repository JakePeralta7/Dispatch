"""Board and status read tools (project-scoped, unpaginated server-side)."""

from __future__ import annotations

from dispatch_mcp.helpers.boards import do_list_boards
from dispatch_mcp.helpers.statuses import do_list_statuses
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
        assert result["total_count"] == 2
        assert result["has_more"] is False
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/boards")
        assert call.params is None

    def test_pagination_is_sliced_locally(self):
        client = FakeClient([make_response({"items": BOARDS})])
        result = do_list_boards(client, 11, page=1, limit=1)
        assert result["items"] == BOARDS[:1]
        assert result["has_more"] is True
        assert result["next_page"] == 2


class TestListStatuses:
    def test_path_and_envelope(self):
        client = FakeClient([make_response({"items": STATUSES})])
        result = do_list_statuses(client, 11)
        assert result["items"] == STATUSES
        assert result["total_count"] == 2
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/statuses")
        assert call.params is None

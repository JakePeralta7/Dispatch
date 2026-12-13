"""Comment read tools (unpaginated server-side)."""

from __future__ import annotations

from dispatch_mcp.helpers.comments import do_list_task_comments
from tests.fakes import FakeClient, make_response

COMMENTS = [
    {"id": 1, "body_text": "first"},
    {"id": 2, "body_text": "second"},
    {"id": 3, "body_text": "third"},
]


class TestListTaskComments:
    def test_path_and_local_pagination(self):
        client = FakeClient([make_response({"items": COMMENTS})])
        result = do_list_task_comments(client, 5, page=2, limit=2)
        assert result["items"] == COMMENTS[2:]
        assert result["total_count"] == 3
        assert result["has_more"] is False
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/tasks/5/comments")
        assert call.params is None

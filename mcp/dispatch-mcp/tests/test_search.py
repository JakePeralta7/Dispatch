"""Search tool (cursor-paginated server-side; pages walked by cursor)."""

from __future__ import annotations

from dispatch_mcp.helpers.search import do_search
from tests.fakes import FakeClient, make_response

HITS = [
    {"task_id": 1, "key": "DSP-1", "matched_in": "title"},
    {"task_id": 2, "key": "DSP-2", "matched_in": "title"},
    {"task_id": 3, "key": "DSP-3", "matched_in": "comment"},
    {"task_id": 4, "key": "WEB-4", "matched_in": "key"},
]


class TestSearch:
    def test_first_page_fetches_limit_plus_probe(self):
        client = FakeClient([make_response({"items": HITS[:3]})])
        result = do_search(client, "fix", page=1, limit=2)
        assert result["items"] == HITS[:2]
        assert result["has_more"] is True
        assert result["next_page"] == 2
        assert result["total_count"] is None
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/search")
        assert call.params == {"q": "fix", "limit": 3}

    def test_second_page_walks_the_cursor(self):
        client = FakeClient(
            [
                make_response({"items": HITS[:2], "next_cursor": "cursor-1"}),
                make_response({"items": HITS[2:]}),
            ]
        )
        result = do_search(client, "fix", page=2, limit=2)
        assert result["items"] == HITS[2:]
        assert result["has_more"] is False
        assert client.calls[0].params == {"q": "fix", "limit": 2}
        assert client.calls[1].params == {"q": "fix", "limit": 3, "cursor": "cursor-1"}

    def test_page_beyond_top_hits_is_empty(self):
        client = FakeClient([make_response({"items": HITS[:2]})])
        result = do_search(client, "fix", page=3, limit=2)
        assert result["items"] == []
        assert result["returned_count"] == 0
        assert result["has_more"] is False

    def test_server_cursor_keeps_has_more_honest_at_the_page_cap(self):
        client = FakeClient([make_response({"items": HITS[:2], "next_cursor": "cursor-1"})])
        result = do_search(client, "fix", page=1, limit=2)
        assert result["items"] == HITS[:2]
        assert result["has_more"] is True
        assert result["next_page"] == 2

    def test_filters_are_forwarded(self):
        client = FakeClient([make_response({"items": HITS[:1]})])
        do_search(
            client,
            "fix",
            project_id=[1, 2],
            status_id=[9],
            assignee_me=True,
            search_type="subtask",
        )
        assert client.calls[0].params == {
            "q": "fix",
            "limit": 21,
            "project_id": [1, 2],
            "status_id": [9],
            "assignee_id": "me",
            "type": "subtask",
        }

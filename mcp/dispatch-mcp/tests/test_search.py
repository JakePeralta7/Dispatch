"""Search tool (top-N limit only server-side; pages sliced locally)."""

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

    def test_second_page_fetches_enough_hits_and_slices(self):
        client = FakeClient([make_response({"items": HITS})])
        result = do_search(client, "fix", page=2, limit=2)
        assert result["items"] == HITS[2:]
        assert result["has_more"] is False
        # Fetch covers page 1 + page 2 + probe row.
        assert client.calls[0].params == {"q": "fix", "limit": 5}

    def test_page_beyond_top_hits_is_empty(self):
        client = FakeClient([make_response({"items": HITS[:2]})])
        result = do_search(client, "fix", page=3, limit=2)
        assert result["items"] == []
        assert result["returned_count"] == 0
        assert result["has_more"] is False

"""Inbox tool (before_id cursor, newest first)."""

from __future__ import annotations

from dispatch_mcp.helpers.inbox import (
    do_list_inbox,
    do_mark_all_inbox_read,
    do_mark_inbox_read,
)
from tests.fakes import FakeClient, make_response

ENTRIES = [
    {"id": 10, "verb": "task.created"},
    {"id": 9, "verb": "comment.added"},
    {"id": 8, "verb": "task.updated"},
]


class TestListInbox:
    def test_first_page_without_cursor_param(self):
        client = FakeClient([make_response({"items": ENTRIES})])
        result = do_list_inbox(client, page=1, limit=2)
        assert result["items"] == ENTRIES[:2]
        assert result["has_more"] is True
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/inbox")
        assert call.params == {"limit": 3}

    def test_unread_only_and_before_id_pass_through(self):
        client = FakeClient([make_response({"items": []})])
        do_list_inbox(client, before_id=10, unread_only=True)
        assert client.calls[0].params == {"before_id": 10, "unread_only": True, "limit": 21}

    def test_second_page_walks_cursor_to_last_returned_id(self):
        page2 = [{"id": 7, "verb": "task.created"}]
        client = FakeClient([make_response({"items": ENTRIES}), make_response({"items": page2})])
        result = do_list_inbox(client, page=2, limit=2)
        assert result["items"] == page2
        assert result["has_more"] is False
        # Descending cursor advances below the last item returned on page 1 (id 9).
        assert client.calls[1].params == {"before_id": 9, "limit": 3}


class TestMarkInboxRead:
    def test_posts_activity_ids(self):
        client = FakeClient([make_response({"marked": 2})])
        assert do_mark_inbox_read(client, [10, 9]) == {"marked": 2}
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/inbox/read")
        assert call.json == {"activity_ids": [10, 9]}

    def test_mark_all_posts_no_body(self):
        client = FakeClient([make_response({"marked": 5})])
        assert do_mark_all_inbox_read(client) == {"marked": 5}
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/inbox/read-all")
        assert call.json is None

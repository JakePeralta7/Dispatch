"""Comment read tools (limit/offset server-side)."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.comments import (
    do_add_comment_reaction,
    do_create_comment,
    do_delete_comment,
    do_list_task_comments,
    do_remove_comment_reaction,
    do_resolve_comment,
    do_unresolve_comment,
    do_update_comment,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

COMMENTS = [
    {"id": 1, "body_text": "first"},
    {"id": 2, "body_text": "second"},
    {"id": 3, "body_text": "third"},
]


class TestListTaskComments:
    def test_path_and_server_pagination(self):
        client = FakeClient([make_response({"items": COMMENTS[2:]})])
        result = do_list_task_comments(client, 5, page=2, limit=2)
        assert result["items"] == COMMENTS[2:]
        assert result["total_count"] is None
        assert result["has_more"] is False
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/tasks/5/comments")
        assert call.params == {"offset": 2, "limit": 3}

    def test_resolved_filter_is_a_query_param(self):
        client = FakeClient([make_response({"items": COMMENTS})])
        do_list_task_comments(client, 5, resolved=True)
        assert client.calls[0].params == {"resolved": "true", "offset": 0, "limit": 51}
        client = FakeClient([make_response({"items": COMMENTS})])
        do_list_task_comments(client, 5, resolved=False)
        assert client.calls[0].params == {"resolved": "false", "offset": 0, "limit": 51}


class TestCreateComment:
    def test_posts_body_json(self):
        body = {"type": "doc", "content": []}
        client = FakeClient([make_response({"id": 7, "body_text": "hi"})])
        do_create_comment(client, 5, body_json=body)
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/tasks/5/comments")
        assert call.json == {"body_json": body}

    def test_omitted_body_sends_empty_object(self):
        client = FakeClient([make_response({"id": 7})])
        do_create_comment(client, 5)
        assert client.calls[0].json == {}

    def test_reply_sends_parent_comment_id(self):
        client = FakeClient([make_response({"id": 7})])
        do_create_comment(client, 5, body_json={"type": "doc"}, parent_comment_id=3)
        assert client.calls[0].json == {"body_json": {"type": "doc"}, "parent_comment_id": 3}


class TestUpdateComment:
    def test_patches_comment_route(self):
        body = {"type": "doc"}
        client = FakeClient([make_response({"id": 7})])
        do_update_comment(client, 7, body_json=body)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/comments/7")
        assert call.json == {"body_json": body}


class TestReactions:
    def test_add_posts_emoji(self):
        client = FakeClient([make_response({"emoji": "thumbsup", "count": 2})])
        result = do_add_comment_reaction(client, 7, "thumbsup")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/comments/7/reactions")
        assert call.json == {"emoji": "thumbsup"}
        assert result["count"] == 2

    def test_remove_deletes_encoded_emoji_path(self):
        client = FakeClient([make_response(None, status=204)])
        result = do_remove_comment_reaction(client, 7, "👍")
        call = client.calls[0]
        assert call.method == "DELETE"
        assert call.path == "/comments/7/reactions/%F0%9F%91%8D"
        assert result == {"deleted": True, "status": 204}


class TestResolve:
    def test_resolve_and_unresolve_call_their_routes(self):
        client = FakeClient(
            [
                make_response({"id": 7, "resolved_at": "2026-01-01T00:00:00Z"}),
                make_response({"id": 7, "resolved_at": None}),
            ]
        )
        assert do_resolve_comment(client, 7)["resolved_at"] is not None
        assert do_unresolve_comment(client, 7)["resolved_at"] is None
        assert [(call.method, call.path) for call in client.calls] == [
            ("POST", "/comments/7/resolve"),
            ("POST", "/comments/7/unresolve"),
        ]

    def test_resolve_payload_keeps_the_real_author(self):
        # Resolve is member+, not author-only: the MCP must not rewrite the
        # API's nested author into the resolving caller.
        payload = {
            "id": 7,
            "author_id": 2,
            "author": {"id": 2, "username": "bob", "display_name": "Bob"},
            "resolved_by_id": 3,
            "resolved_by": {"id": 3, "username": "mina", "display_name": "Mina"},
        }
        client = FakeClient([make_response(payload)])
        assert do_resolve_comment(client, 7) == payload


class TestDeleteComment:
    def test_requires_confirm_then_deletes(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_comment(client, 7)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        do_delete_comment(client, 7, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == ("DELETE", "/comments/7")

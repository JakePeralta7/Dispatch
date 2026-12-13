"""Comment read tools (unpaginated server-side)."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.comments import (
    do_create_comment,
    do_delete_comment,
    do_list_task_comments,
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
    def test_path_and_local_pagination(self):
        client = FakeClient([make_response({"items": COMMENTS})])
        result = do_list_task_comments(client, 5, page=2, limit=2)
        assert result["items"] == COMMENTS[2:]
        assert result["total_count"] == 3
        assert result["has_more"] is False
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/tasks/5/comments")
        assert call.params is None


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


class TestUpdateComment:
    def test_patches_comment_route(self):
        body = {"type": "doc"}
        client = FakeClient([make_response({"id": 7})])
        do_update_comment(client, 7, body_json=body)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/comments/7")
        assert call.json == {"body_json": body}


class TestDeleteComment:
    def test_requires_confirm_then_deletes(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_comment(client, 7)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        do_delete_comment(client, 7, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == ("DELETE", "/comments/7")

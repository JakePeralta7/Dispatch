"""External-sharing tools (E19): share links and guests."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.sharing import (
    do_create_share_link,
    do_get_guest,
    do_get_share_link,
    do_invite_guest,
    do_list_guests,
    do_list_share_links,
    do_revoke_guest,
    do_revoke_share_link,
    do_update_guest,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

LINK = {
    "id": 4,
    "scope": "project",
    "token_prefix": "abc123",
    "has_password": False,
    "access_count": 0,
}
GUEST = {"user_id": 3, "username": "client", "project_grants": [{"project_id": 11}]}


class TestShareLinkReads:
    def test_list_uses_offset_paging(self):
        client = FakeClient([make_response({"items": [LINK]})])
        result = do_list_share_links(client, 11, page=2, limit=5)
        assert result["items"] == [LINK]
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/share-links")
        assert call.params == {"offset": 5, "limit": 6}

    def test_get_path(self):
        client = FakeClient([make_response(LINK)])
        assert do_get_share_link(client, 11, 4)["id"] == 4
        assert (client.calls[0].method, client.calls[0].path) == (
            "GET",
            "/projects/11/share-links/4",
        )


class TestShareLinkWrites:
    def test_create_posts_scope_and_omits_none(self):
        client = FakeClient([make_response({**LINK, "token": "t", "public_path": "/share/t"})])
        created = do_create_share_link(client, 11, "task", task_id=5, label="Client")
        assert created["token"] == "t"
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/11/share-links")
        assert call.json == {"scope": "task", "task_id": 5, "label": "Client"}

    def test_create_includes_password_when_given(self):
        client = FakeClient([make_response({**LINK, "token": "t"})])
        do_create_share_link(client, 11, "project", password="open sesame 42")
        assert client.calls[0].json == {"scope": "project", "password": "open sesame 42"}

    def test_revoke_requires_confirm_and_dry_run_previews(self):
        client = FakeClient([make_response(LINK)])
        with pytest.raises(DispatchMcpError) as caught:
            do_revoke_share_link(client, 11, 4)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []

        plan = do_revoke_share_link(client, 11, 4, dry_run=True)
        assert plan["dry_run"] is True
        assert plan["plan"]["target"]["id"] == 4
        assert len(client.calls) == 1  # the plan's GET, no DELETE
        assert (client.calls[0].method, client.calls[0].path) == (
            "GET",
            "/projects/11/share-links/4",
        )

        client.calls.clear()
        client.responses.append(make_response(None, status=204))
        assert do_revoke_share_link(client, 11, 4, confirm=True) == {
            "deleted": True,
            "status": 204,
        }
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/projects/11/share-links/4",
        )


class TestGuestTools:
    def test_list_and_get(self):
        client = FakeClient([make_response({"items": [GUEST]}), make_response(GUEST)])
        listed = do_list_guests(client, 7)
        assert listed["items"] == [GUEST]
        assert client.calls[0].params == {"offset": 0, "limit": 21}
        assert do_get_guest(client, 7, 3)["user_id"] == 3
        assert (client.calls[1].method, client.calls[1].path) == ("GET", "/workspaces/7/guests/3")

    def test_invite_posts_grants_and_invitation_flag(self):
        client = FakeClient([make_response(GUEST)])
        grants = [{"project_id": 11, "access": "comment"}]
        do_invite_guest(client, 7, 3, grants, send_invitation=True)
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/workspaces/7/guests")
        assert call.json == {
            "user_id": 3,
            "project_grants": grants,
            "send_invitation": True,
        }

    def test_update_patches_grants(self):
        client = FakeClient([make_response(GUEST)])
        do_update_guest(client, 7, 3, [{"project_id": 12, "access": "read"}])
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/workspaces/7/guests/3")
        assert call.json == {"project_grants": [{"project_id": 12, "access": "read"}]}

    def test_revoke_requires_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError):
            do_revoke_guest(client, 7, 3)
        assert client.calls == []
        assert do_revoke_guest(client, 7, 3, confirm=True) == {"deleted": True, "status": 204}
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/workspaces/7/guests/3",
        )

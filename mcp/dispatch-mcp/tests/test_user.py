"""Current-user read tool (GET /auth/me)."""

from __future__ import annotations

from dispatch_mcp.helpers.user import do_get_me
from tests.fakes import FakeClient, make_response

ME = {
    "id": 1,
    "username": "ada",
    "email": "ada@example.invalid",
    "display_name": "Ada",
    "is_instance_admin": False,
    "is_disabled": False,
    "last_login_at": None,
    "created_at": "2026-01-01T00:00:00Z",
    "updated_at": "2026-01-01T00:00:00Z",
}


class TestGetMe:
    def test_path_and_payload(self):
        client = FakeClient([make_response(ME)])
        result = do_get_me(client)
        assert result == ME
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/auth/me")
        assert call.params is None

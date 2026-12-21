"""Form tools: builder reads, CRUD bodies, token lifecycle and submissions."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.forms import (
    do_create_form,
    do_delete_form,
    do_get_form,
    do_get_form_submission,
    do_list_form_submissions,
    do_list_forms,
    do_regenerate_form_token,
    do_revoke_form_token,
    do_submit_form,
    do_update_form,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

FORM = {
    "id": 5,
    "project_id": 3,
    "name": "Bug intake",
    "is_active": True,
    "has_public_token": True,
    "public_token_prefix": "abcd1234",
    "submission_count": 2,
    "updated_at": "2026-01-01T00:00:00Z",
}
SUBMISSION = {
    "id": 7,
    "form_id": 5,
    "task_id": 9,
    "task_key": "DSP-9",
    "source": "public",
    "status": "accepted",
    "values": {"1": "Title"},
    "created_at": "2026-01-01T00:00:00Z",
}


class TestReads:
    def test_list_forms_uses_the_project_path(self):
        client = FakeClient([make_response({"items": [FORM]})])
        assert do_list_forms(client, 3)["items"] == [FORM]
        assert (client.calls[0].method, client.calls[0].path) == ("GET", "/projects/3/forms")

    def test_get_form_and_submission(self):
        client = FakeClient(
            [
                make_response(FORM),
                make_response(SUBMISSION),
                make_response({"items": [SUBMISSION]}),
            ]
        )
        assert do_get_form(client, 3, 5) == FORM
        assert do_get_form_submission(client, 3, 5, 7) == SUBMISSION
        assert do_list_form_submissions(client, 3, 5).get("items") is not None
        assert [call.path for call in client.calls] == [
            "/projects/3/forms/5",
            "/projects/3/forms/5/submissions/7",
            "/projects/3/forms/5/submissions",
        ]


class TestWrites:
    def test_create_posts_fields_and_defaults(self):
        client = FakeClient([make_response({**FORM, "public_token": "tok"}, status=201)])
        do_create_form(
            client,
            3,
            "Bug intake",
            [{"kind": "title", "label": "Title", "is_required": True}],
            default_priority="high",
            default_tag_ids=[1, 2],
        )
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/3/forms")
        assert call.json == {
            "name": "Bug intake",
            "fields": [{"kind": "title", "label": "Title", "is_required": True}],
            "is_active": True,
            "default_priority": "high",
            "default_tag_ids": [1, 2],
        }

    def test_update_requires_a_mutable_field_and_clears_explicitly(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_form(client, 3, 5)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

        client = FakeClient([make_response(FORM)])
        do_update_form(client, 3, 5, clear=["description"])
        assert client.calls[0].json == {"description": None}

    def test_update_rejects_setting_and_clearing_the_same_member(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_form(client, 3, 5, description="New", clear=["description"])
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_update_rejects_unknown_clear_members(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_form(client, 3, 5, clear=["project_id"])
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_update_checks_expected_updated_at_before_writing(self):
        client = FakeClient([make_response(FORM)])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_form(client, 3, 5, name="New", expected_updated_at="1999-01-01T00:00:00Z")
        assert caught.value.code == "CONFLICT"
        assert len(client.calls) == 1  # the precondition read only

    def test_delete_requires_confirm_and_dry_run_previews(self):
        client = FakeClient([make_response(FORM)])
        preview = do_delete_form(client, 3, 5, dry_run=True)
        assert preview["plan"]["target"]["name"] == "Bug intake"
        assert len(client.calls) == 1

        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_form(client, 3, 5)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert do_delete_form(client, 3, 5, confirm=True) == {"deleted": True, "status": 204}

    def test_token_lifecycle_paths(self):
        client = FakeClient(
            [
                make_response({"public_token": "new", "public_path": "/forms/new"}),
                make_response(None, status=204),
            ]
        )
        assert do_regenerate_form_token(client, 3, 5)["public_token"] == "new"
        assert do_revoke_form_token(client, 3, 5) == {"deleted": True, "status": 204}
        assert [(call.method, call.path) for call in client.calls] == [
            ("POST", "/projects/3/forms/5/token"),
            ("DELETE", "/projects/3/forms/5/token"),
        ]

    def test_submit_posts_answers_and_optional_attachments(self):
        client = FakeClient([make_response(SUBMISSION, status=201)])
        result = do_submit_form(
            client,
            3,
            5,
            [{"field_id": 1, "value": "Title"}],
            attachments=[{"filename": "notes.txt", "data_base64": "aGk="}],
        )
        assert result == SUBMISSION
        assert client.calls[0].json == {
            "values": [{"field_id": 1, "value": "Title"}],
            "attachments": [{"filename": "notes.txt", "data_base64": "aGk="}],
        }

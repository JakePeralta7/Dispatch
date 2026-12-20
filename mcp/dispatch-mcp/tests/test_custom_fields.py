"""Custom-field tools: workspace library CRUD and project enablement."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.custom_fields import (
    do_create_workspace_custom_field,
    do_delete_workspace_custom_field,
    do_disable_project_custom_field,
    do_enable_project_custom_field,
    do_get_workspace_custom_field,
    do_list_project_custom_fields,
    do_list_workspace_custom_fields,
    do_update_project_custom_field,
    do_update_workspace_custom_field,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

FIELD = {
    "id": 4,
    "workspace_id": 7,
    "name": "Severity",
    "field_type": "single_select",
    "description": None,
    "options": [{"id": "high", "label": "High", "color": "#f00"}],
    "is_archived": False,
}
FIELDS = [FIELD, {**FIELD, "id": 5, "name": "Due date", "field_type": "date", "options": []}]
PROJECT_FIELD = {
    "project_id": 11,
    "field": FIELD,
    "is_required": True,
    "default_value": "high",
    "position_key": "a0",
}


class TestListWorkspaceCustomFields:
    def test_defaults_to_active_fields_and_slices_locally(self):
        client = FakeClient([make_response({"items": FIELDS})])
        result = do_list_workspace_custom_fields(client, 7, page=2, limit=1)
        assert result["items"] == FIELDS[1:]
        assert result["total_count"] == 2
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7/custom-fields")
        assert call.params is None

    def test_include_archived_is_sent_only_when_requested(self):
        client = FakeClient([make_response({"items": FIELDS})])
        do_list_workspace_custom_fields(client, 7, include_archived=True)
        assert client.calls[0].params == {"include_archived": True}


class TestGetWorkspaceCustomField:
    def test_path(self):
        client = FakeClient([make_response(FIELD)])
        assert do_get_workspace_custom_field(client, 7, 4) == FIELD
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7/custom-fields/4")


class TestListProjectCustomFields:
    def test_path_and_envelope(self):
        rows = [PROJECT_FIELD]
        client = FakeClient([make_response({"items": rows})])
        result = do_list_project_custom_fields(client, 11)
        assert result["items"] == rows
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/projects/11/custom-fields")
        assert call.params is None


class TestCreateWorkspaceCustomField:
    def test_posts_name_and_type_omitting_none(self):
        client = FakeClient([make_response(FIELD, status=201)])
        do_create_workspace_custom_field(client, 7, "Severity", "single_select")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/workspaces/7/custom-fields")
        assert call.json == {"name": "Severity", "field_type": "single_select"}

    def test_includes_description_and_options(self):
        options = [{"id": "high", "label": "High", "color": "#f00"}]
        client = FakeClient([make_response(FIELD, status=201)])
        do_create_workspace_custom_field(
            client, 7, "Severity", "single_select", description="How bad", options=options
        )
        assert client.calls[0].json == {
            "name": "Severity",
            "field_type": "single_select",
            "description": "How bad",
            "options": options,
        }


class TestUpdateWorkspaceCustomField:
    def test_patches_only_given_fields_but_keeps_false(self):
        client = FakeClient([make_response(FIELD)])
        do_update_workspace_custom_field(client, 7, 4, is_archived=False)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/workspaces/7/custom-fields/4")
        assert call.json == {"is_archived": False}

    def test_clear_description_sends_an_explicit_null(self):
        client = FakeClient([make_response(FIELD)])
        do_update_workspace_custom_field(client, 7, 4, clear_description=True)
        assert client.calls[0].json == {"description": None}

    def test_description_and_clear_together_are_rejected(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_workspace_custom_field(client, 7, 4, description="x", clear_description=True)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []


class TestDeleteWorkspaceCustomField:
    def test_requires_confirm_then_deletes(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_workspace_custom_field(client, 7, 4)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        assert do_delete_workspace_custom_field(client, 7, 4, confirm=True) == {
            "deleted": True,
            "status": 204,
        }
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/workspaces/7/custom-fields/4",
        )


class TestEnableProjectCustomField:
    def test_posts_field_and_required_flag(self):
        client = FakeClient([make_response(PROJECT_FIELD, status=201)])
        do_enable_project_custom_field(client, 11, 4)
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/projects/11/custom-fields")
        assert call.json == {"field_id": 4, "is_required": False}

    def test_includes_default_when_given(self):
        client = FakeClient([make_response(PROJECT_FIELD, status=201)])
        do_enable_project_custom_field(client, 11, 4, is_required=True, default_value="high")
        assert client.calls[0].json == {
            "field_id": 4,
            "is_required": True,
            "default_value": "high",
        }


class TestUpdateProjectCustomField:
    def test_patches_only_given_settings(self):
        client = FakeClient([make_response(PROJECT_FIELD)])
        do_update_project_custom_field(client, 11, 4, is_required=True)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/projects/11/custom-fields/4")
        assert call.json == {"is_required": True}

    def test_clear_default_sends_an_explicit_null(self):
        client = FakeClient([make_response(PROJECT_FIELD)])
        do_update_project_custom_field(client, 11, 4, clear_default=True)
        assert client.calls[0].json == {"default_value": None}

    def test_clear_default_and_value_together_are_rejected(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_project_custom_field(client, 11, 4, default_value="high", clear_default=True)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []


class TestDisableProjectCustomField:
    def test_requires_confirm_then_deletes(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_disable_project_custom_field(client, 11, 4)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        do_disable_project_custom_field(client, 11, 4, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/projects/11/custom-fields/4",
        )


class TestHardenedWrites:
    def test_delete_dry_run_returns_a_plan_without_deleting(self):
        client = FakeClient([make_response({"items": [FIELD]})])
        preview = do_delete_workspace_custom_field(client, 7, 4, dry_run=True)
        assert preview["dry_run"] is True and preview["deleted"] is False
        plan = preview["plan"]
        assert plan["target"]["name"] == "Severity"
        assert plan["plan_token"]
        assert all(call.method == "GET" for call in client.calls)

    def test_delete_plan_token_round_trip_verifies_then_deletes(self):
        dry_client = FakeClient([make_response({"items": [FIELD]})])
        preview = do_delete_workspace_custom_field(dry_client, 7, 4, dry_run=True)
        token = preview["plan"]["plan_token"]
        apply_client = FakeClient(
            [make_response({"items": [FIELD]}), make_response(None, status=204)]
        )
        result = do_delete_workspace_custom_field(
            apply_client, 7, 4, confirm=True, plan_token=token
        )
        assert result == {"deleted": True, "status": 204}
        assert [call.method for call in apply_client.calls] == ["GET", "DELETE"]

    def test_update_enforces_expected_updated_at(self):
        field = {**FIELD, "updated_at": "2026-01-01T00:00:00Z"}
        client = FakeClient([make_response({"items": [field]})])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_workspace_custom_field(
                client, 7, 4, name="Renamed", expected_updated_at="2026-02-02T00:00:00Z"
            )
        assert caught.value.code == "CONFLICT"
        assert all(call.method == "GET" for call in client.calls)

        matching = FakeClient([make_response({"items": [field]}), make_response(field)])
        assert (
            do_update_workspace_custom_field(
                matching, 7, 4, name="Renamed", expected_updated_at=field["updated_at"]
            )["id"]
            == 4
        )
        assert [call.method for call in matching.calls] == ["GET", "PATCH"]

    def test_update_requires_at_least_one_mutable_field(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_project_custom_field(client, 11, 4)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_create_replays_under_the_same_idempotency_key(self):
        client = FakeClient([make_response(FIELD, status=201)])
        first = do_create_workspace_custom_field(
            client, 7, "Severity", "single_select", idempotency_key="k1"
        )
        second = do_create_workspace_custom_field(
            client, 7, "Severity", "single_select", idempotency_key="k1"
        )
        assert first["id"] == second["id"] == 4
        assert second["idempotency_replayed"] is True
        assert len([call for call in client.calls if call.method == "POST"]) == 1
        with pytest.raises(DispatchMcpError) as caught:
            do_create_workspace_custom_field(client, 7, "Other", "text", idempotency_key="k1")
        assert caught.value.code == "INVALID_INPUT"

    def test_disable_dry_run_targets_the_project_field(self):
        client = FakeClient([make_response({"items": [PROJECT_FIELD]})])
        preview = do_disable_project_custom_field(client, 11, 4, dry_run=True)
        assert preview["plan"]["target"]["project_id"] == 11
        assert preview["plan"]["target"]["name"] == "Severity"
        assert all(call.method == "GET" for call in client.calls)

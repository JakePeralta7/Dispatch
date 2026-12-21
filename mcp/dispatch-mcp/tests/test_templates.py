"""Template tools: library reads, CRUD bodies and instantiation gates."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers.templates import (
    do_create_project_template,
    do_create_task_template,
    do_delete_project_template,
    do_get_project_template,
    do_get_task_template,
    do_instantiate_project_template,
    do_instantiate_task_template,
    do_list_project_templates,
    do_list_task_templates,
    do_update_project_template,
    do_update_task_template,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

PROJECT_TEMPLATE = {
    "id": 2,
    "workspace_id": 7,
    "name": "Delivery",
    "description": None,
    "is_archived": False,
    "task_count": 3,
    "subtask_count": 1,
    "field_count": 2,
    "updated_at": "2026-01-01T00:00:00Z",
}
TASK_TEMPLATE = {
    "id": 4,
    "workspace_id": 7,
    "name": "Incident",
    "title": "Investigate",
    "priority": "high",
    "tag_names": ["bug"],
    "subtasks": [{"title": "Reproduce"}],
    "updated_at": "2026-01-01T00:00:00Z",
}


class TestReads:
    def test_list_project_templates_sends_archived_only_when_requested(self):
        client = FakeClient([make_response({"items": [PROJECT_TEMPLATE]})])
        result = do_list_project_templates(client, 7)
        assert result["items"] == [PROJECT_TEMPLATE]
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7/project-templates")
        assert call.params is None

        client = FakeClient([make_response({"items": [PROJECT_TEMPLATE]})])
        do_list_project_templates(client, 7, include_archived=True)
        assert client.calls[0].params == {"include_archived": True}

    def test_get_paths(self):
        client = FakeClient([make_response(PROJECT_TEMPLATE), make_response(TASK_TEMPLATE)])
        assert do_get_project_template(client, 7, 2) == PROJECT_TEMPLATE
        assert do_get_task_template(client, 7, 4) == TASK_TEMPLATE
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/workspaces/7/project-templates/2"),
            ("GET", "/workspaces/7/task-templates/4"),
        ]

    def test_list_task_templates_uses_the_workspace_path(self):
        client = FakeClient([make_response({"items": [TASK_TEMPLATE]})])
        assert do_list_task_templates(client, 7)["items"] == [TASK_TEMPLATE]
        assert client.calls[0].path == "/workspaces/7/task-templates"


class TestProjectTemplateWrites:
    def test_create_snapshots_project(self):
        client = FakeClient([make_response(PROJECT_TEMPLATE, status=201)])
        do_create_project_template(client, 7, 11, "Delivery", description="Ships")
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/workspaces/7/project-templates")
        assert call.json == {
            "project_id": 11,
            "name": "Delivery",
            "description": "Ships",
        }

    def test_update_patches_only_given_fields(self):
        client = FakeClient([make_response(PROJECT_TEMPLATE)])
        do_update_project_template(client, 7, 2, is_archived=False)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/workspaces/7/project-templates/2")
        assert call.json == {"is_archived": False}

    def test_delete_requires_confirm(self):
        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_project_template(client, 7, 2)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        assert do_delete_project_template(client, 7, 2, confirm=True) == {
            "deleted": True,
            "status": 204,
        }

    def test_dry_run_previews_without_writing(self):
        client = FakeClient([make_response({"items": [PROJECT_TEMPLATE]})])
        preview = do_delete_project_template(client, 7, 2, dry_run=True)
        assert preview["plan"]["target"]["name"] == "Delivery"
        assert len(client.calls) == 1  # the lookup only

    def test_instantiate_forwards_policy_dates_and_idempotency(self):
        body = {
            "project": {
                "id": 12,
                "workspace_id": 7,
                "name": "Copy",
                "slug": "copy",
                "key_prefix": "CPY",
                "description": None,
                "is_archived": False,
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
                "role": "owner",
            },
            "counts": {"tasks": 2},
            "warnings": [],
            "task_keys": {},
            "replayed": False,
        }
        client = FakeClient([make_response(body, status=201)])
        do_instantiate_project_template(
            client,
            7,
            2,
            name="Copy",
            start_date="2026-04-01",
            skip_weekends=True,
            assignee_policy="owner",
            owner_id=3,
            idempotency_key="retry-1",
        )
        call = client.calls[0]
        assert (call.method, call.path) == (
            "POST",
            "/workspaces/7/project-templates/2/instantiate",
        )
        assert call.json == {
            "name": "Copy",
            "start_date": "2026-04-01",
            "owner_id": 3,
            "skip_weekends": True,
            "assignee_policy": "owner",
        }
        assert call.idempotency_key == "retry-1"


class TestTaskTemplateWrites:
    def test_create_posts_definition(self):
        client = FakeClient([make_response(TASK_TEMPLATE, status=201)])
        do_create_task_template(
            client,
            7,
            "Incident",
            "Investigate",
            priority="high",
            tag_names=["bug"],
            subtasks=[{"title": "Reproduce"}],
        )
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/workspaces/7/task-templates")
        assert call.json == {
            "name": "Incident",
            "title": "Investigate",
            "priority": "high",
            "tag_names": ["bug"],
            "subtasks": [{"title": "Reproduce"}],
        }

    def test_update_requires_a_mutable_field(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_task_template(client, 7, 4)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_update_patches_given_fields(self):
        client = FakeClient([make_response(TASK_TEMPLATE)])
        do_update_task_template(client, 7, 4, tag_names=[])
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/workspaces/7/task-templates/4")
        assert call.json == {"tag_names": []}

    def test_instantiate_forwards_overrides(self):
        task = {
            "id": 9,
            "key": "DSP-9",
            "title": "Incident 42",
        }
        body = {"task": task, "subtask_ids": [10, 11], "warnings": [], "replayed": False}
        client = FakeClient([make_response(body, status=201)])
        result = do_instantiate_task_template(
            client,
            11,
            4,
            title="Incident 42",
            status_id=3,
            board_id=7,
            assignee_id=5,
            idempotency_key="retry-2",
        )
        assert result["subtask_ids"] == [10, 11]
        call = client.calls[0]
        assert (call.method, call.path) == (
            "POST",
            "/projects/11/task-templates/4/instantiate",
        )
        assert call.json == {
            "title": "Incident 42",
            "status_id": 3,
            "board_id": 7,
            "assignee_id": 5,
        }
        assert call.idempotency_key == "retry-2"

    def test_create_idempotency_rejects_changed_arguments(self):
        client = FakeClient([make_response(TASK_TEMPLATE, status=201)])
        first = do_create_task_template(
            client, 7, "Incident", "Investigate", idempotency_key="template-fp-1"
        )
        replayed = do_create_task_template(
            client, 7, "Incident", "Investigate", idempotency_key="template-fp-1"
        )
        assert replayed["idempotency_replayed"] is True
        assert replayed["id"] == first["id"]
        with pytest.raises(DispatchMcpError) as caught:
            do_create_task_template(
                client, 7, "Incident", "Changed title", idempotency_key="template-fp-1"
            )
        assert caught.value.code == "INVALID_INPUT"
        assert "idempotency_key_reused" in str(caught.value)
        assert len(client.calls) == 1

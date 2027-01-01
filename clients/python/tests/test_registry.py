"""Registry semantics and every validation rule."""

from __future__ import annotations

import pytest

from dispatch_client import operations
from dispatch_client.errors import ConfigurationError
from dispatch_client.operations import OPERATIONS, default_registry
from dispatch_client.registry import (
    IdempotencySupport,
    Operation,
    OperationRegistry,
    ReplaySemantics,
    Scope,
    path_placeholders,
)


def make_operation(**overrides: object) -> Operation:
    """A valid base operation with optional overrides."""
    values: dict[str, object] = {
        "id": "tasks.get",
        "method": "GET",
        "path": "/tasks/{task_id}",
        "resource": "tasks",
        "required_scope": Scope.READ,
        "request_model": None,
        "response_model": None,
        "path_params": ("task_id",),
    }
    values.update(overrides)
    return Operation(**values)  # type: ignore[arg-type]


def assert_invalid(registry: OperationRegistry, fragment: str) -> None:
    with pytest.raises(ConfigurationError, match=fragment):
        registry.validate()


# -- the default table -------------------------------------------------------


def test_default_registry_is_valid() -> None:
    registry = default_registry()
    registry.validate()
    assert len(registry) == len(OPERATIONS) == 155


def test_default_operation_ids() -> None:
    assert default_registry().ids() == (
        "tasks.create",
        "tasks.get",
        "tasks.update",
        "tasks.assignees.add",
        "tasks.assignees.remove",
        "tasks.assignees.set_primary",
        "tasks.approval.get",
        "tasks.approval.request",
        "tasks.approval.decide",
        "tasks.approval.cancel",
        "approvals.list",
        "tasks.move",
        "tasks.list",
        "tasks.list_mine",
        "tasks.delete",
        "tasks.get_recurrence",
        "tasks.set_recurrence",
        "tasks.delete_recurrence",
        "statuses.list",
        "projects.get",
        "projects.overview.get",
        "projects.overview.update",
        "projects.status_updates.get",
        "projects.overview.resources.add",
        "projects.overview.resources.update",
        "projects.overview.resources.delete",
        "projects.overview.resources.reorder",
        "projects.status_updates.list",
        "projects.status_updates.create",
        "projects.status_updates.update",
        "projects.status_updates.delete",
        "projects.status_updates.comments.list",
        "projects.status_updates.comments.create",
        "projects.status_updates.comments.update",
        "projects.status_updates.comments.delete",
        "auth.me",
        "comments.list",
        "comments.create",
        "project_templates.list",
        "project_templates.create",
        "project_templates.get",
        "project_templates.update",
        "project_templates.delete",
        "project_templates.instantiate",
        "task_templates.list",
        "task_templates.create",
        "task_templates.get",
        "task_templates.update",
        "task_templates.delete",
        "task_templates.instantiate",
        "saved_filters.list",
        "saved_filters.get",
        "saved_filters.create",
        "saved_filters.update",
        "saved_filters.delete",
        "saved_filters.set_default",
        "saved_filters.clear_default",
        "inbox.unread_count",
        "notifications.get_preferences",
        "notifications.update_preferences",
        "notifications.list_mutes",
        "notifications.create_mute",
        "notifications.delete_mute",
        "dashboards.list",
        "dashboards.create",
        "dashboards.get",
        "dashboards.update",
        "dashboards.delete",
        "dashboards.set_default",
        "dashboards.clear_default",
        "dashboards.data",
        "dashboards.project",
        "dashboards.widgets.create",
        "dashboards.widgets.update",
        "dashboards.widgets.delete",
        "dashboards.widgets.data",
        "automation_catalog.list",
        "automation_rules.list",
        "automation_rules.create",
        "automation_rules.get",
        "automation_rules.update",
        "automation_rules.delete",
        "automation_rules.duplicate",
        "automation_rules.dry_run",
        "automation_rules.run",
        "automation_runs.list",
        "automation_runs.get",
        "automation_runs.retry",
        "workspace_automation_rules.list",
        "workspace_automation_rules.create",
        "workspace_automation_rules.get",
        "workspace_automation_rules.update",
        "workspace_automation_rules.delete",
        "forms.list",
        "forms.create",
        "forms.get",
        "forms.update",
        "forms.delete",
        "forms.regenerate_token",
        "forms.revoke_token",
        "forms.submissions.list",
        "forms.submissions.get",
        "forms.submissions.create",
        "goals.list",
        "goals.create",
        "goals.get",
        "goals.update",
        "goals.delete",
        "goals.projects.link",
        "goals.projects.unlink",
        "goals.tasks.link",
        "goals.tasks.unlink",
        "strategy_map.get",
        "portfolios.list",
        "portfolios.create",
        "portfolios.get",
        "portfolios.update",
        "portfolios.delete",
        "portfolios.projects.link",
        "portfolios.projects.unlink",
        "time_entries.list",
        "time_entries.get",
        "time_entries.create",
        "time_entries.update",
        "time_entries.delete",
        "time_entries.stop",
        "time_entries.list_task",
        "time_entries.task_summary",
        "timers.start",
        "timers.current",
        "timers.stop",
        "timesheets.list",
        "timesheets.get",
        "timesheets.submit",
        "timesheets.withdraw",
        "timesheets.approve",
        "timesheets.reject",
        "workload.workspace",
        "workload.project",
        "workload.get_settings",
        "workload.update_settings",
        "workload.list_capacities",
        "workload.set_capacity",
        "workload.clear_capacity",
        "share_links.list",
        "share_links.create",
        "share_links.get",
        "share_links.revoke",
        "guests.list",
        "guests.invite",
        "guests.get",
        "guests.update",
        "guests.revoke",
        "guests.projects.grant",
        "guests.projects.revoke",
    )


def test_tasks_create_declares_idempotency_and_replay() -> None:
    operation = default_registry().get("tasks.create")
    assert operation.method == "POST"
    assert operation.path == "/projects/{project_id}/tasks"
    assert operation.required_scope is Scope.WRITE
    assert operation.idempotency is IdempotencySupport.OPTIONAL
    assert operation.replay is ReplaySemantics.HEADER
    assert operation.path_params == ("project_id",)


def test_tasks_delete_is_retry_safe_with_a_reason() -> None:
    operation = default_registry().get("tasks.delete")
    assert operation.retry_safe is True
    assert operation.retry_reason == "DELETE is idempotent by contract"


def test_every_operation_declares_a_response_model_except_documented_204() -> None:
    documented_204 = {
        "tasks.delete",
        "tasks.delete_recurrence",
        "tasks.assignees.add",
        "tasks.assignees.remove",
        "tasks.assignees.set_primary",
        "project_templates.delete",
        "task_templates.delete",
        "saved_filters.delete",
        "saved_filters.clear_default",
        "notifications.delete_mute",
        "dashboards.delete",
        "dashboards.clear_default",
        "dashboards.widgets.delete",
        "automation_rules.delete",
        "workspace_automation_rules.delete",
        "projects.overview.resources.delete",
        "projects.status_updates.delete",
        "projects.status_updates.comments.delete",
        "forms.delete",
        "forms.revoke_token",
        "goals.delete",
        "goals.projects.unlink",
        "goals.tasks.unlink",
        "portfolios.delete",
        "portfolios.projects.unlink",
        "time_entries.delete",
        "workload.clear_capacity",
        "share_links.revoke",
        "guests.revoke",
        "guests.projects.revoke",
    }
    for operation in default_registry():
        if operation.id in documented_204:
            # Dispatch answers 204 No Content: there is no wire schema and the
            # executor returns data=None; documented in operations.py.
            assert operation.response_model is None
        else:
            assert operation.response_model is not None, operation.id


def test_safe_operations_are_retry_safe() -> None:
    for operation in default_registry():
        if operation.method == "GET":
            assert operation.retry_safe is True, operation.id


def test_default_registry_has_subtask_through_tasks_create_only() -> None:
    ids = default_registry().ids()
    assert not any("subtask" in operation_id for operation_id in ids)
    task_create = default_registry().get("tasks.create")
    assert task_create.request_model is not None
    assert "parent_task_id" in task_create.request_model.model_fields


# -- registry container ------------------------------------------------------


def test_register_get_and_for_resource() -> None:
    registry = OperationRegistry()
    operation = make_operation()
    registry.register(operation)
    assert registry.get("tasks.get") is operation
    assert registry.for_resource("tasks") == (operation,)
    assert registry.for_resource("projects") == ()
    assert len(registry) == 1
    with pytest.raises(KeyError, match="unknown operation"):
        registry.get("nope")


def test_extend_returns_a_new_registry() -> None:
    original = OperationRegistry((make_operation(),))
    extended = original.extend((make_operation(id="tasks.list", method="GET", path="/tasks"),))
    assert original.ids() == ("tasks.get",)
    assert extended.ids() == ("tasks.get", "tasks.list")


def test_operation_normalizes_method_and_path_params() -> None:
    operation = Operation(
        id="tasks.get",
        method="get",
        path="/tasks/{task_id}",
        resource="tasks",
        required_scope=Scope.READ,
        request_model=None,
        response_model=None,
        path_params=["task_id"],  # type: ignore[arg-type]
    )
    assert operation.method == "GET"
    assert operation.path_params == ("task_id",)


def test_path_placeholders() -> None:
    assert path_placeholders("/projects/{project_id}/tasks/{task_id}") == (
        "project_id",
        "task_id",
    )
    assert path_placeholders("/auth/me") == ()


# -- validate() rules --------------------------------------------------------


def test_validate_fails_on_duplicate_ids() -> None:
    registry = OperationRegistry((make_operation(), make_operation(path="/other/{task_id}")))
    assert_invalid(registry, "duplicate operation id")


def test_validate_fails_on_duplicate_route() -> None:
    registry = OperationRegistry((make_operation(), make_operation(id="tasks.other")))
    assert_invalid(registry, "duplicate route")


def test_validate_fails_on_undeclared_placeholder() -> None:
    registry = OperationRegistry((make_operation(path_params=()),))
    assert_invalid(registry, "path placeholder {task_id} is not declared")


def test_validate_fails_on_declared_param_missing_from_path() -> None:
    registry = OperationRegistry((make_operation(path="/tasks", path_params=("task_id",)),))
    assert_invalid(registry, "path parameter 'task_id' does not appear")


def test_validate_fails_on_duplicate_path_params() -> None:
    registry = OperationRegistry((make_operation(path_params=("task_id", "task_id")),))
    assert_invalid(registry, "path_params contains duplicates")


def test_validate_fails_on_write_scope_for_safe_method() -> None:
    registry = OperationRegistry((make_operation(required_scope=Scope.WRITE),))
    assert_invalid(registry, "write scope on safe method")


def test_validate_fails_on_read_scope_for_unsafe_method() -> None:
    registry = OperationRegistry(
        (
            make_operation(
                method="PATCH",
                required_scope=Scope.READ,
            ),
        )
    )
    assert_invalid(registry, "read scope on unsafe method")


def test_validate_fails_on_idempotency_for_non_post() -> None:
    registry = OperationRegistry(
        (
            make_operation(
                method="GET",
                idempotency=IdempotencySupport.OPTIONAL,
            ),
        )
    )
    assert_invalid(registry, "idempotency support on non-POST")


def test_validate_fails_on_replay_without_idempotency() -> None:
    registry = OperationRegistry((make_operation(replay=ReplaySemantics.HEADER),))
    assert_invalid(registry, "replay semantics without idempotency")


def test_validate_fails_on_unknown_api_version() -> None:
    registry = OperationRegistry((make_operation(api_version="v2"),))
    assert_invalid(registry, "unknown api_version")


def test_validate_fails_on_retry_safe_write_without_reason() -> None:
    registry = OperationRegistry(
        (make_operation(method="DELETE", required_scope=Scope.WRITE, retry_safe=True),)
    )
    assert_invalid(registry, "needs a retry_reason")


def test_validate_accepts_retry_safe_write_with_reason() -> None:
    registry = OperationRegistry(
        (
            make_operation(
                method="DELETE",
                required_scope=Scope.WRITE,
                retry_safe=True,
                retry_reason="DELETE is idempotent by contract",
            ),
        )
    )
    registry.validate()


def test_validate_accepts_retry_safe_safe_method_without_reason() -> None:
    OperationRegistry((make_operation(retry_safe=True),)).validate()


def test_validate_fails_on_api_prefix_in_path() -> None:
    registry = OperationRegistry((make_operation(path="/api/v1/tasks/{task_id}"),))
    assert_invalid(registry, "relative to /api/v1")


def test_validate_fails_on_relative_path() -> None:
    registry = OperationRegistry((make_operation(path="tasks/{task_id}"),))
    assert_invalid(registry, "must start with '/'")


def test_validate_fails_on_unsupported_method() -> None:
    registry = OperationRegistry((make_operation(method="FETCH"),))
    assert_invalid(registry, "unsupported HTTP method")


def test_validate_reports_every_problem_at_once() -> None:
    registry = OperationRegistry(
        (
            make_operation(api_version="v9"),
            make_operation(path="/tasks", path_params=("task_id",)),
        )
    )
    with pytest.raises(ConfigurationError) as excinfo:
        registry.validate()
    message = str(excinfo.value)
    assert "unknown api_version" in message
    assert "does not appear in the path" in message


# -- CLI ----------------------------------------------------------------------


def test_cli_check_prints_the_table_and_validates(capsys: pytest.CaptureFixture[str]) -> None:
    from dispatch_client.registry import main

    assert main(["--check"]) == 0
    out = capsys.readouterr()
    assert "tasks.create" in out.out
    assert "registry OK: 155 operations" in out.out
    assert out.err == ""


def test_cli_check_fails_with_an_invalid_registry(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from dispatch_client.registry import main

    invalid = OperationRegistry((make_operation(api_version="v9"),))
    monkeypatch.setattr(operations, "default_registry", lambda: invalid)
    assert main(["--check"]) == 1
    out = capsys.readouterr()
    assert "registry check failed" in out.err

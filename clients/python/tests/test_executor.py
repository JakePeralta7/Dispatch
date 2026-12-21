"""Executor request building, result mapping, resources and client facade."""

from __future__ import annotations

import ast
import asyncio
import dataclasses
import json
import time
from pathlib import Path

import pytest
from fakes import (
    comment_read_payload,
    items,
    project_read_payload,
    status_read_payload,
    task_detail_payload,
    task_read_payload,
    user_read_payload,
)
from pydantic import SecretStr

import dispatch_client.resources as resources_module
from dispatch_client.client import AsyncDispatchClient, DispatchClient
from dispatch_client.errors import (
    ConfigurationError,
    NotFoundError,
    PluginError,
    ProtocolError,
    TransportError,
    ValidationFailedError,
)
from dispatch_client.executor import OperationResult, SyncExecutor
from dispatch_client.models import (
    ProjectTemplateInstantiate,
    TaskCreate,
    TaskDetailRead,
    TaskPatch,
)
from dispatch_client.operations import default_registry
from dispatch_client.plugins.base import (
    ErrorContext,
    Plugin,
    PluginChain,
    PluginSlot,
    RequestContext,
    ResponseContext,
)
from dispatch_client.plugins.builtin import CorrelationPlugin, RequestMetric, TelemetryPlugin
from dispatch_client.registry import OperationRegistry
from dispatch_client.resources import (
    AuthResource,
    FormsResource,
    ProjectsResource,
    SavedFiltersResource,
    StatusesResource,
    TasksResource,
    TemplatesResource,
    TimeTrackingResource,
    typed_operation_ids,
)
from dispatch_client.retry import RetryPolicy
from dispatch_client.testing import FakeTransport, make_response
from dispatch_client.transport import RawResponse, Timeout

BASE_URL = "https://dispatch.example.com/api/v1"
TOKEN = SecretStr("super-secret-token")


def make_executor(
    transport: FakeTransport,
    *,
    chain: PluginChain | None = None,
    retry: RetryPolicy | None = None,
    registry: OperationRegistry | None = None,
    timeout: Timeout | None = None,
    sleep=None,
) -> SyncExecutor:
    return SyncExecutor(
        transport,
        registry=registry if registry is not None else default_registry(),
        base_url=BASE_URL,
        chain=chain if chain is not None else PluginChain.build([]),
        retry=retry,
        timeout=timeout,
        clock=time.monotonic,
        sleep=sleep if sleep is not None else (lambda delay: None),
    )


def make_client(transport: FakeTransport, **kwargs) -> DispatchClient:
    return DispatchClient("https://dispatch.example.com", TOKEN, transport=transport, **kwargs)


# -- request building -------------------------------------------------------------


def test_builds_a_get_request() -> None:
    transport = FakeTransport([make_response(200, task_detail_payload())])
    result = make_executor(transport).execute("tasks.get", path_params={"task_id": 42})
    request = transport.requests[0]
    assert request.method == "GET"
    assert request.url == f"{BASE_URL}/tasks/42"
    assert request.headers == {"Accept": "application/json"}
    assert request.content is None
    assert result.status == 200


def test_renders_and_quotes_path_parameters() -> None:
    transport = FakeTransport([make_response(200, {"items": []})])
    make_executor(transport).execute("tasks.list", path_params={"project_id": "a b/c"})
    assert transport.requests[0].url == f"{BASE_URL}/projects/a%20b%2Fc/tasks"


def test_missing_path_parameter_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="missing path parameter"):
        make_executor(FakeTransport()).execute("tasks.get")


def test_unexpected_path_parameter_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="unexpected path parameter"):
        make_executor(FakeTransport()).execute(
            "tasks.get", path_params={"task_id": 1, "project_id": 2}
        )


def test_unknown_operation_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="unknown operation id"):
        make_executor(FakeTransport()).execute("tasks.nope")


def test_merges_query_parameters() -> None:
    transport = FakeTransport([make_response(200, {"items": []})])
    make_executor(transport).execute(
        "tasks.list",
        path_params={"project_id": 1},
        query={"status_id": 3, "q": "hello world", "tag_id": [1, 2], "due": None},
    )
    assert transport.requests[0].url == (
        f"{BASE_URL}/projects/1/tasks?status_id=3&q=hello+world&tag_id=1&tag_id=2"
    )


def test_serializes_a_model_body_with_only_set_fields() -> None:
    transport = FakeTransport([make_response(200, task_read_payload())])
    make_executor(transport).execute(
        "tasks.update", path_params={"task_id": 1}, body=TaskPatch(title="Renamed")
    )
    request = transport.requests[0]
    assert request.method == "PATCH"
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.content or b"{}") == {"title": "Renamed"}


def test_serializes_a_mapping_body() -> None:
    transport = FakeTransport([make_response(201, task_read_payload())])
    make_executor(transport).execute(
        "tasks.create", path_params={"project_id": 1}, body={"title": "New"}
    )
    assert transport.requests[0].content == b'{"title": "New"}'


def test_rejects_an_unsupported_body_type() -> None:
    transport = FakeTransport([make_response(200, task_read_payload())])
    with pytest.raises(ConfigurationError, match="request body must be"):
        make_executor(transport).execute(
            "tasks.update",
            path_params={"task_id": 1},
            body=42,  # type: ignore[arg-type]
        )


def test_per_operation_timeout_override_is_bounded() -> None:
    registry = OperationRegistry(
        (dataclasses.replace(default_registry().get("tasks.get"), timeout_seconds=7.5),)
    )
    transport = FakeTransport([make_response(200, task_detail_payload())])
    executor = make_executor(transport, registry=registry, timeout=Timeout(connect=2.0))
    executor.execute("tasks.get", path_params={"task_id": 1})
    request = transport.requests[0]
    assert request.timeout.read == 7.5
    assert request.timeout.connect == 2.0


def test_invalid_per_operation_timeout_is_rejected() -> None:
    registry = OperationRegistry(
        (dataclasses.replace(default_registry().get("tasks.get"), timeout_seconds=500.0),)
    )
    with pytest.raises(ConfigurationError, match="timeout.read"):
        make_executor(FakeTransport(), registry=registry).execute(
            "tasks.get", path_params={"task_id": 1}
        )


# -- typed results -----------------------------------------------------------------


def test_maps_a_response_to_its_typed_model() -> None:
    transport = FakeTransport(
        [
            make_response(
                200,
                task_detail_payload(title="Detail"),
                headers={"x-request-id": "srv-1"},
            )
        ]
    )
    result = make_executor(transport).execute("tasks.get", path_params={"task_id": 1})
    assert isinstance(result.data, TaskDetailRead)
    assert result.data.title == "Detail"
    assert result.operation_id == "tasks.get"
    assert result.request_id == "srv-1"
    assert result.attempts == 1
    assert result.replayed is False
    assert result.plugin_issues == ()


def test_maps_an_items_envelope() -> None:
    transport = FakeTransport([make_response(200, items(task_read_payload()))])
    result = make_executor(transport).execute("tasks.list", path_params={"project_id": 1})
    assert result.data.items[0].key == "DSP-1"  # type: ignore[union-attr]


def test_204_returns_no_data() -> None:
    transport = FakeTransport([make_response(204)])
    result = make_executor(transport).execute("tasks.delete", path_params={"task_id": 1})
    assert result.status == 204
    assert result.data is None


def test_detects_a_replayed_idempotent_response() -> None:
    transport = FakeTransport(
        [make_response(201, task_read_payload(), headers={"Idempotency-Replayed": "True"})]
    )
    result = make_executor(transport).execute(
        "tasks.create", path_params={"project_id": 1}, body=TaskCreate(title="x")
    )
    assert result.replayed is True


def test_does_not_flag_replay_without_the_header() -> None:
    transport = FakeTransport([make_response(201, task_read_payload())])
    result = make_executor(transport).execute(
        "tasks.create", path_params={"project_id": 1}, body=TaskCreate(title="x")
    )
    assert result.replayed is False


# -- protocol errors ---------------------------------------------------------------


def test_non_json_success_body_is_a_protocol_error() -> None:
    transport = FakeTransport([RawResponse(200, {}, b"not-json", "req-1")])
    with pytest.raises(ProtocolError) as excinfo:
        make_executor(transport).execute("tasks.get", path_params={"task_id": 1})
    assert excinfo.value.request_id == "req-1"
    assert excinfo.value.status == 200


def test_shape_mismatch_is_a_protocol_error() -> None:
    transport = FakeTransport([make_response(200, {"id": 1})])
    with pytest.raises(ProtocolError, match="did not match TaskDetailRead"):
        make_executor(transport).execute("tasks.get", path_params={"task_id": 1})


def test_empty_body_for_a_typed_operation_is_a_protocol_error() -> None:
    transport = FakeTransport([make_response(200)])
    with pytest.raises(ProtocolError, match="empty body"):
        make_executor(transport).execute("tasks.get", path_params={"task_id": 1})


def test_204_with_a_body_is_a_protocol_error() -> None:
    transport = FakeTransport([RawResponse(204, {}, b"{}", None)])
    with pytest.raises(ProtocolError, match="with a body"):
        make_executor(transport).execute("tasks.delete", path_params={"task_id": 1})


# -- error mapping -----------------------------------------------------------------


def test_maps_the_error_envelope_with_request_context() -> None:
    transport = FakeTransport(
        [
            RawResponse(
                404,
                {"content-type": "application/json"},
                b'{"code": "not_found", "detail": "no such task"}',
                "req-404",
            )
        ]
    )
    with pytest.raises(NotFoundError) as excinfo:
        make_executor(transport).execute("tasks.get", path_params={"task_id": 1})
    assert excinfo.value.request_id == "req-404"
    assert excinfo.value.status == 404
    assert excinfo.value.code == "not_found"


def test_maps_a_validation_failure_with_fields() -> None:
    transport = FakeTransport(
        [
            RawResponse(
                422,
                {},
                (
                    b'{"code": "validation_error", "detail": "bad",'
                    b' "errors": [{"field": "title", "code": "missing",'
                    b' "detail": "required"}]}'
                ),
                None,
            )
        ]
    )
    with pytest.raises(ValidationFailedError) as excinfo:
        make_executor(transport).execute(
            "tasks.create", path_params={"project_id": 1}, body=TaskCreate(title="x")
        )
    assert excinfo.value.fields == {"title": ["required"]}


def test_transport_failure_carries_the_sent_request_id() -> None:
    transport = FakeTransport([TimeoutError("timed out")])
    executor = make_executor(
        transport,
        retry=RetryPolicy(max_attempts=1),
        chain=PluginChain.build([CorrelationPlugin()]),
    )
    with pytest.raises(TransportError) as excinfo:
        executor.execute("tasks.get", path_params={"task_id": 1})
    sent = transport.requests[0]
    assert excinfo.value.request_id == sent.headers["X-Request-ID"]
    assert "timed out" in str(excinfo.value)


def test_error_messages_are_redacted_before_raising() -> None:
    message = f"no task for {TOKEN.get_secret_value()} (token=abc123)"
    transport = FakeTransport(
        [
            RawResponse(
                404,
                {},
                b'{"code": "not_found", "detail": "' + message.encode() + b'"}',
                "req-1",
            )
        ]
    )
    with pytest.raises(NotFoundError) as excinfo:
        make_client(transport).execute("tasks.get", path_params={"task_id": 1})
    leaked = str(excinfo.value)
    assert TOKEN.get_secret_value() not in leaked
    assert "abc123" not in leaked
    assert "no task for" in leaked
    assert excinfo.value.request_id == "req-1"
    assert excinfo.value.args == (excinfo.value.message,)


def test_error_details_are_attached_as_notes() -> None:
    class HintPlugin(Plugin):
        id = "hint"

        def on_error(self, ctx: ErrorContext) -> None:
            ctx.add_detail("hint", "check the task id")

    transport = FakeTransport([make_response(404, {"code": "not_found", "detail": "gone"})])
    with pytest.raises(NotFoundError) as excinfo:
        make_client(transport, plugins=[HintPlugin()]).execute(
            "tasks.get", path_params={"task_id": 1}
        )
    assert any("hint: check the task id" in note for note in excinfo.value.__notes__)


# -- plugin integration ---------------------------------------------------------------


class _SecretFailingPlugin(Plugin):
    id = "secret-fail"

    def __init__(self, hook: str, secret: str) -> None:
        self._hook = hook
        self._secret = secret

    def before_request(self, ctx: RequestContext) -> None:
        if self._hook == "before":
            raise RuntimeError(f"Authorization: Bearer {self._secret} token={self._secret}")

    def after_response(self, ctx: ResponseContext) -> None:
        if self._hook == "after":
            raise RuntimeError(f"Authorization: Bearer {self._secret} token={self._secret}")


class ErrorRecorder(Plugin):
    id = "error-recorder"

    def __init__(self) -> None:
        self.errors: list[Exception] = []

    def on_error(self, ctx: ErrorContext) -> None:
        self.errors.append(ctx.error)


class _AsyncScriptedTransport:
    def __init__(self, responses: list[RawResponse]) -> None:
        self.requests: list[object] = []
        self.responses = list(responses)
        self.closed = False

    async def send(self, request: object) -> RawResponse:
        self.requests.append(request)
        return self.responses.pop(0)

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.parametrize(("hook", "attempts"), [("before", 0), ("after", 1)])
def test_secret_bearing_plugin_failures_are_redacted_and_observed(hook: str, attempts: int) -> None:
    transport = FakeTransport([make_response(200, task_detail_payload())])
    recorder = ErrorRecorder()
    metrics: list[RequestMetric] = []
    client = make_client(
        transport,
        plugins=[
            _SecretFailingPlugin(hook, TOKEN.get_secret_value()),
            recorder,
            TelemetryPlugin(metrics.append),
        ],
    )
    with pytest.raises(PluginError) as excinfo:
        client.execute("tasks.get", path_params={"task_id": 1})

    error = excinfo.value
    assert error.plugin_id == "secret-fail"
    leaked = str(error)
    assert TOKEN.get_secret_value() not in leaked
    assert TOKEN.get_secret_value() not in error.message
    assert TOKEN.get_secret_value() not in str(error.args)
    assert "[REDACTED]" in error.message
    assert len(recorder.errors) == 1
    assert isinstance(recorder.errors[0], PluginError)
    assert len(metrics) == 1
    assert metrics[0].error_code == "plugin_error"
    assert metrics[0].status is None
    assert metrics[0].attempts == attempts
    assert len(transport.requests) == attempts


@pytest.mark.parametrize(("hook", "attempts"), [("before", 0), ("after", 1)])
async def test_secret_bearing_plugin_failures_are_redacted_and_observed_async(
    hook: str, attempts: int
) -> None:
    transport = _AsyncScriptedTransport([make_response(200, task_detail_payload())])
    recorder = ErrorRecorder()
    metrics: list[RequestMetric] = []
    client = AsyncDispatchClient(
        "https://dispatch.example.com",
        TOKEN,
        transport=transport,  # type: ignore[arg-type]
        plugins=[
            _SecretFailingPlugin(hook, TOKEN.get_secret_value()),
            recorder,
            TelemetryPlugin(metrics.append),
        ],
    )
    try:
        with pytest.raises(PluginError) as excinfo:
            await client.execute("tasks.get", path_params={"task_id": 1})
    finally:
        await client.aclose()

    error = excinfo.value
    assert error.plugin_id == "secret-fail"
    assert TOKEN.get_secret_value() not in str(error)
    assert TOKEN.get_secret_value() not in error.message
    assert "[REDACTED]" in error.message
    assert len(recorder.errors) == 1
    assert isinstance(recorder.errors[0], PluginError)
    assert len(metrics) == 1
    assert metrics[0].error_code == "plugin_error"
    assert metrics[0].status is None
    assert metrics[0].attempts == attempts
    assert len(transport.requests) == attempts


def test_request_preparation_failures_run_error_hooks_and_telemetry() -> None:
    transport = FakeTransport()
    recorder = ErrorRecorder()
    metrics: list[RequestMetric] = []
    client = make_client(
        transport,
        plugins=[recorder, TelemetryPlugin(metrics.append)],
    )
    with pytest.raises(ConfigurationError, match="request body must be"):
        client.execute(
            "tasks.update",
            path_params={"task_id": 1},
            body=42,  # type: ignore[arg-type]
        )
    assert transport.requests == []
    assert len(recorder.errors) == 1
    assert isinstance(recorder.errors[0], ConfigurationError)
    assert len(metrics) == 1
    assert metrics[0].error_code == "configuration_error"
    assert metrics[0].attempts == 0


def test_after_response_failure_does_not_emit_a_success_metric() -> None:
    transport = FakeTransport([make_response(200, task_detail_payload())])
    metrics: list[RequestMetric] = []
    client = make_client(
        transport,
        plugins=[
            _SecretFailingPlugin("after", "not-a-configured-secret"),
            TelemetryPlugin(metrics.append),
        ],
    )
    with pytest.raises(PluginError):
        client.execute("tasks.get", path_params={"task_id": 1})
    assert [metric.error_code for metric in metrics] == ["plugin_error"]


def test_successful_response_emits_exactly_one_success_metric() -> None:
    transport = FakeTransport([make_response(200, task_detail_payload())])
    metrics: list[RequestMetric] = []
    client = make_client(transport, plugins=[TelemetryPlugin(metrics.append)])
    client.execute("tasks.get", path_params={"task_id": 1})
    assert len(metrics) == 1
    assert metrics[0].error_code is None
    assert metrics[0].status == 200
    assert metrics[0].attempts == 1


def test_client_plugins_populate_headers() -> None:
    transport = FakeTransport([make_response(201, task_read_payload())])
    client = make_client(transport)
    client.execute(
        "tasks.create",
        path_params={"project_id": 1},
        body=TaskCreate(title="x"),
        idempotency_key="idem-1",
        request_id="caller-rid",
    )
    headers = transport.requests[0].headers
    assert headers["Authorization"] == f"Bearer {TOKEN.get_secret_value()}"
    assert headers["X-Request-ID"] == "caller-rid"
    assert headers["Idempotency-Key"] == "idem-1"
    assert headers["Content-Type"] == "application/json"


class ObservingPlugin(Plugin):
    id = "observer"
    slot = PluginSlot.OBSERVABILITY

    def __init__(self) -> None:
        self.response: ResponseContext | None = None

    def after_response(self, ctx: ResponseContext) -> None:
        self.response = ctx


def test_after_response_sees_the_typed_data() -> None:
    plugin = ObservingPlugin()
    chain = PluginChain.build([plugin])
    transport = FakeTransport([make_response(200, task_detail_payload())])
    make_executor(transport, chain=chain).execute("tasks.get", path_params={"task_id": 1})
    assert plugin.response is not None
    assert isinstance(plugin.response.data, TaskDetailRead)


class BodySetter(Plugin):
    id = "body-setter"

    def before_request(self, ctx: RequestContext) -> None:
        ctx.body.replace({"injected": True})


def test_body_replaced_by_a_plugin_gets_a_content_type() -> None:
    chain = PluginChain.build([BodySetter()])
    transport = FakeTransport([make_response(200, {"items": []})])
    make_executor(transport, chain=chain).execute("tasks.list", path_params={"project_id": 1})
    request = transport.requests[0]
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.content or b"{}") == {"injected": True}


# -- resources -------------------------------------------------------------------------


def test_resource_methods_call_their_operations() -> None:
    transport = FakeTransport(
        [
            make_response(200, user_read_payload()),
            make_response(200, project_read_payload()),
            make_response(200, items(status_read_payload())),
            make_response(200, task_detail_payload()),
        ]
    )
    client = make_client(transport)
    assert client.auth.me().data.username == "ada"  # type: ignore[union-attr]
    assert client.projects.get(2).data.id == 1  # type: ignore[union-attr]
    assert client.statuses.list(2).status == 200
    assert client.tasks.get(5).status == 200
    urls = [request.url for request in transport.requests]
    assert urls == [
        f"{BASE_URL}/auth/me",
        f"{BASE_URL}/projects/2",
        f"{BASE_URL}/projects/2/statuses",
        f"{BASE_URL}/tasks/5",
    ]


def test_automations_resource_builds_paths_and_forwards_version() -> None:
    transport = FakeTransport(
        [
            make_response(200, {"items": []}),
            make_response(204),
        ]
    )
    client = make_client(transport)
    assert client.automations.list_rules(3).status == 200
    assert client.automations.delete_rule(3, 7, version=2).status == 204
    urls = [request.url for request in transport.requests]
    assert urls == [
        f"{BASE_URL}/projects/3/automation-rules",
        f"{BASE_URL}/projects/3/automation-rules/7?version=2",
    ]


def test_goals_and_portfolios_resource_paths() -> None:
    transport = FakeTransport(
        [
            make_response(200, {"items": []}),
            make_response(204),
            make_response(204),
            make_response(200, {"items": []}),
            make_response(204),
            make_response(204),
        ]
    )
    client = make_client(transport)
    assert client.goals.list(7).status == 200
    assert client.goals.delete(3).status == 204
    assert client.goals.unlink_project(3, 2).status == 204
    assert client.portfolios.list(7).status == 200
    assert client.portfolios.delete(4).status == 204
    assert client.portfolios.unlink_project(4, 2).status == 204
    assert [(request.method, request.url) for request in transport.requests] == [
        ("GET", f"{BASE_URL}/workspaces/7/goals"),
        ("DELETE", f"{BASE_URL}/goals/3"),
        ("DELETE", f"{BASE_URL}/goals/3/projects/2"),
        ("GET", f"{BASE_URL}/workspaces/7/portfolios"),
        ("DELETE", f"{BASE_URL}/portfolios/4"),
        ("DELETE", f"{BASE_URL}/portfolios/4/projects/2"),
    ]


def test_goals_list_forwards_filters() -> None:
    transport = FakeTransport([make_response(200, {"items": []})])
    make_client(transport).goals.list(
        7,
        kind="key_result",
        status="at_risk",
        owner_id=3,
        parent_goal_id=5,
    )
    assert transport.requests[0].url == (
        f"{BASE_URL}/workspaces/7/goals?kind=key_result&status=at_risk&owner_id=3&parent_goal_id=5"
    )


def test_tasks_create_forwards_the_idempotency_key() -> None:
    transport = FakeTransport([make_response(201, task_read_payload())])
    client = make_client(transport)
    client.tasks.create(1, TaskCreate(title="x"), idempotency_key="key-1")
    assert transport.requests[0].headers["Idempotency-Key"] == "key-1"


def test_tasks_list_forwards_filters() -> None:
    transport = FakeTransport([make_response(200, {"items": []})])
    make_client(transport).tasks.list(1, status_id=3, assignee_id=2)
    assert transport.requests[0].url.endswith("/projects/1/tasks?status_id=3&assignee_id=2")


def test_tasks_delete_maps_to_the_delete_operation() -> None:
    transport = FakeTransport([make_response(204)])
    result = make_client(transport).tasks.delete(9)
    assert transport.requests[0].method == "DELETE"
    assert transport.requests[0].url == f"{BASE_URL}/tasks/9"
    assert result.data is None


def test_templates_resource_builds_paths_and_forwards_idempotency() -> None:
    transport = FakeTransport(
        [
            make_response(200, {"items": []}),
            make_response(201, {"project": project_read_payload(), "counts": {}}),
        ]
    )
    client = make_client(transport)
    client.templates.list_project_templates(7, include_archived=True)
    client.templates.instantiate_project_template(
        7,
        2,
        ProjectTemplateInstantiate(name="Copy"),
        idempotency_key="key-9",
    )
    assert transport.requests[0].url.endswith(
        "/workspaces/7/project-templates?include_archived=true"
    )
    second = transport.requests[1]
    assert second.url == f"{BASE_URL}/workspaces/7/project-templates/2/instantiate"
    assert second.headers["Idempotency-Key"] == "key-9"


def test_task_assignee_writes_map_to_their_operations() -> None:
    transport = FakeTransport([make_response(204), make_response(204), make_response(204)])
    client = make_client(transport)
    client.tasks.add_assignee(9, 3)
    client.tasks.remove_assignee(9, 3)
    client.tasks.set_primary_assignee(9, 3)
    assert [(request.method, request.url) for request in transport.requests] == [
        ("PUT", f"{BASE_URL}/tasks/9/assignees/3"),
        ("DELETE", f"{BASE_URL}/tasks/9/assignees/3"),
        ("POST", f"{BASE_URL}/tasks/9/assignees/3/primary"),
    ]


def test_forms_resource_maps_paths_and_pagination() -> None:
    form_payload = {
        "id": 5,
        "project_id": 3,
        "name": "Intake",
        "description": None,
        "is_active": True,
        "has_public_token": True,
        "public_token_prefix": "abcd1234",
        "token_created_at": None,
        "public_token_last_used_at": None,
        "expires_at": None,
        "submission_limit": None,
        "submission_count": 0,
        "confirmation_message": "Thanks!",
        "redirect_url": None,
        "default_title": None,
        "default_description": None,
        "default_priority": "none",
        "default_assignee_id": None,
        "default_tag_ids": [],
        "default_due_days": None,
        "fields": [],
        "created_by_id": 1,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    transport = FakeTransport([make_response(200, form_payload), make_response(200, items())])
    client = make_client(transport)
    client.forms.get(3, 5)
    client.forms.list_submissions(3, 5, limit=10, offset=20)
    assert [(request.method, request.url) for request in transport.requests] == [
        ("GET", f"{BASE_URL}/projects/3/forms/5"),
        ("GET", f"{BASE_URL}/projects/3/forms/5/submissions?limit=10&offset=20"),
    ]


def test_comments_are_execute_only() -> None:
    transport = FakeTransport([make_response(200, items(comment_read_payload()))])
    result = make_client(transport).execute("comments.list", path_params={"task_id": 1})
    assert result.status == 200
    assert "comments.list" not in typed_operation_ids()


def test_typed_operation_ids_are_registered() -> None:
    registry = default_registry()
    for operation_id in typed_operation_ids():
        registry.get(operation_id)


def test_resource_operation_ids_match_the_code() -> None:
    base = Path(resources_module.__file__).resolve().parent
    classes = {
        "auth.py": AuthResource,
        "projects.py": ProjectsResource,
        "statuses.py": StatusesResource,
        "tasks.py": TasksResource,
        "saved_filters.py": SavedFiltersResource,
        "templates.py": TemplatesResource,
        "forms.py": FormsResource,
        "time_tracking.py": TimeTrackingResource,
    }
    for filename, resource in classes.items():
        tree = ast.parse((base / filename).read_text(encoding="utf-8"))
        used = {
            node.args[0].value
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "_execute"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        }
        assert used == set(resource.operation_ids), filename


# -- client facade ---------------------------------------------------------------------


def test_client_normalizes_the_base_url() -> None:
    client = make_client(FakeTransport())
    assert client.base_url == BASE_URL


def test_client_rejects_plain_http_without_the_opt_in() -> None:
    with pytest.raises(ConfigurationError, match="allow_insecure_http"):
        DispatchClient("http://dispatch.example.com", TOKEN, transport=FakeTransport())


def test_client_accepts_plain_http_with_the_opt_in() -> None:
    client = DispatchClient(
        "http://dispatch.example.com",
        TOKEN,
        transport=FakeTransport(),
        allow_insecure_http=True,
    )
    assert client.base_url == "http://dispatch.example.com/api/v1"


def test_client_blocks_private_networks_by_default() -> None:
    with pytest.raises(ConfigurationError, match="non-public address"):
        DispatchClient("https://127.0.0.1:8443", TOKEN, transport=FakeTransport())


def test_client_allows_private_networks_with_the_opt_in() -> None:
    client = DispatchClient(
        "https://127.0.0.1:8443",
        TOKEN,
        transport=FakeTransport(),
        allow_private_network=True,
    )
    assert client.base_url == "https://127.0.0.1:8443/api/v1"


def test_client_blocks_private_dns_hostnames_via_injected_resolver() -> None:
    with pytest.raises(ConfigurationError, match="non-public address"):
        DispatchClient(
            "https://localtest.me",
            TOKEN,
            transport=FakeTransport(),
            resolver=lambda _host: ("127.0.0.1",),
        )


def test_client_accepts_public_dns_hostnames_via_injected_resolver() -> None:
    client = DispatchClient(
        "https://localtest.me",
        TOKEN,
        transport=FakeTransport(),
        resolver=lambda _host: ("93.184.216.34",),
    )
    assert client.base_url == "https://localtest.me/api/v1"


def test_token_configured_never_exposes_the_token() -> None:
    client = make_client(FakeTransport())
    assert client.token_configured is True
    assert TOKEN.get_secret_value() not in repr(client)
    assert TOKEN.get_secret_value() not in str(client)

    empty = DispatchClient("https://dispatch.example.com", SecretStr(""), transport=FakeTransport())
    assert empty.token_configured is False


def test_client_rejects_a_plain_string_token() -> None:
    with pytest.raises(ConfigurationError, match="SecretStr"):
        DispatchClient(
            "https://dispatch.example.com",
            "plain",
            transport=FakeTransport(),  # type: ignore[arg-type]
        )


def test_client_validates_an_injected_registry() -> None:
    bad = OperationRegistry(
        (dataclasses.replace(default_registry().get("tasks.get"), api_version="v9"),)
    )
    with pytest.raises(ConfigurationError, match="unknown api_version"):
        make_client(FakeTransport(), registry=bad)


def test_client_closes_the_transport() -> None:
    transport = FakeTransport()
    with make_client(transport) as client:
        assert client.token_configured
    assert transport.closed is True


def test_async_client_normalizes_and_exposes_no_token() -> None:
    class AsyncNoopTransport:
        def __init__(self) -> None:
            self.closed = False

        async def send(self, request):  # pragma: no cover - never sent
            raise AssertionError("not sent")

        async def aclose(self) -> None:
            self.closed = True

    transport = AsyncNoopTransport()

    async def scenario() -> None:
        client = AsyncDispatchClient("https://dispatch.example.com", TOKEN, transport=transport)
        assert client.base_url == BASE_URL
        assert client.token_configured is True
        assert TOKEN.get_secret_value() not in repr(client)
        await client.aclose()

    asyncio.run(scenario())
    assert transport.closed is True


def test_operation_result_is_frozen() -> None:
    result = OperationResult(
        operation_id="tasks.get",
        status=200,
        data=None,
        headers={},
        request_id=None,
        attempts=1,
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.status = 500  # type: ignore[misc]

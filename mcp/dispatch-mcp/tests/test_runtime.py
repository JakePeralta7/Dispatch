"""Runtime behaviour: coded errors, redaction, correlation and gates."""

from __future__ import annotations

import asyncio
import logging

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

import dispatch_mcp.server as server
from dispatch_mcp import helpers, runtime
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response, make_settings


def _status_error(payload, *, status: int) -> httpx.HTTPStatusError:
    response = make_response(payload, status=status)
    return httpx.HTTPStatusError(f"HTTP {status}", request=response.request, response=response)


def test_error_carries_code_and_is_a_tool_error() -> None:
    error = DispatchMcpError("NOT_FOUND", "missing")
    assert isinstance(error, ToolError)
    assert error.code == "NOT_FOUND"
    assert error.message == "missing"
    assert str(error) == "NOT_FOUND: missing"


def test_http_status_maps_to_a_code_and_keeps_dispatch_detail() -> None:
    @runtime.dispatch_errors
    def fails() -> None:
        raise _status_error(
            {"code": "not_found", "title": "Not Found", "detail": "Workspace not found."},
            status=404,
        )

    with pytest.raises(DispatchMcpError) as caught:
        fails()
    assert caught.value.code == "NOT_FOUND"
    assert "not_found" in str(caught.value)
    assert "Workspace not found." in str(caught.value)


def test_http_auth_failure_maps_to_auth_failed() -> None:
    @runtime.dispatch_errors
    def fails() -> None:
        raise _status_error({"code": "unauthorized", "detail": "bad token"}, status=401)

    with pytest.raises(DispatchMcpError) as caught:
        fails()
    assert caught.value.code == "AUTH_FAILED"


def test_http_validation_fields_are_preserved() -> None:
    @runtime.dispatch_errors
    def fails() -> None:
        raise _status_error(
            {
                "code": "validation_error",
                "detail": "Request validation failed.",
                "errors": [{"field": "name", "code": "missing", "detail": "Field required"}],
            },
            status=422,
        )

    with pytest.raises(DispatchMcpError) as caught:
        fails()
    assert caught.value.code == "INVALID_INPUT"
    assert "Request validation failed." in str(caught.value)
    assert "Field required" in str(caught.value)


def test_http_detail_ignores_legacy_message_and_fields() -> None:
    error = _status_error(
        {
            "code": "not_found",
            "message": "Legacy workspace missing.",
            "fields": {"name": ["Legacy required"]},
        },
        status=404,
    )
    mapped = runtime.dispatch_error_from_http(error)
    assert mapped.code == "NOT_FOUND"
    assert "not_found" in str(mapped)
    assert "HTTP 404" in str(mapped)
    assert "Legacy workspace missing." not in str(mapped)
    assert "Legacy required" not in str(mapped)


def test_http_detail_falls_back_to_title_then_status() -> None:
    titled = runtime.dispatch_error_from_http(
        _status_error({"code": "not_found", "title": "Not Found"}, status=404)
    )
    assert "Not Found" in str(titled)

    bare = runtime.dispatch_error_from_http(_status_error({"code": "not_found"}, status=404))
    assert "not_found" in str(bare)
    assert "HTTP 404" in str(bare)


def test_value_error_is_wrapped() -> None:
    @runtime.dispatch_errors
    def fails() -> None:
        raise ValueError("bad limit")

    with pytest.raises(DispatchMcpError) as caught:
        fails()
    assert caught.value.code == "INVALID_INPUT"
    assert "bad limit" in str(caught.value)


def test_transport_error_is_wrapped() -> None:
    @runtime.dispatch_errors
    def fails() -> None:
        raise httpx.ConnectError("connection refused")

    with pytest.raises(DispatchMcpError) as caught:
        fails()
    assert caught.value.code == "UPSTREAM_ERROR"


def test_anticipated_error_is_preserved() -> None:
    sentinel = DispatchMcpError("CONFIRMATION_REQUIRED", "nope")

    @runtime.dispatch_errors
    def fails() -> None:
        raise sentinel

    with pytest.raises(DispatchMcpError) as caught:
        fails()
    assert caught.value is sentinel


def test_unexpected_error_is_wrapped_without_leaking() -> None:
    @runtime.dispatch_errors
    def fails() -> None:
        raise RuntimeError("boom password=hunter2")

    with pytest.raises(DispatchMcpError) as caught:
        fails()
    assert caught.value.code == "INTERNAL_ERROR"
    assert "hunter2" not in str(caught.value)


def test_require_confirm() -> None:
    runtime.require_confirm(True, "delete_workspace")
    with pytest.raises(DispatchMcpError) as caught:
        runtime.require_confirm(False, "delete_workspace")
    assert caught.value.code == "CONFIRMATION_REQUIRED"
    assert "confirm=true" in str(caught.value)
    assert "delete_workspace" in str(caught.value)


def test_correlation_id_is_set_during_call_and_reset_after() -> None:
    @runtime.dispatch_errors
    def current() -> str | None:
        return runtime.get_correlation_id()

    cid = current()
    assert cid is not None
    assert len(cid) == 12
    assert runtime.get_correlation_id() is None


def test_sensitive_arguments_are_redacted(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="dispatch_mcp.runtime")

    @runtime.dispatch_errors
    def tool(username: str, password: str, content: str, body: str, api_token: str) -> str:
        return "ok"

    assert tool("admin", "hunter2", "file contents", "task body", "tok-9") == "ok"
    safe_args = next(record.safe_args for record in caplog.records if hasattr(record, "safe_args"))
    assert safe_args["username"] == "admin"
    assert safe_args["password"] == "[REDACTED]"
    assert safe_args["content"] == "[REDACTED]"
    assert safe_args["body"] == "[REDACTED]"
    assert safe_args["api_token"] == "[REDACTED]"
    assert "hunter2" not in str(safe_args)
    assert "tok-9" not in str(safe_args)


def test_bulk_arguments_are_summarized_without_stringifying(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="dispatch_mcp.runtime")

    class ExplodingDocument(dict):
        def __str__(self) -> str:
            raise AssertionError("the whole document must not be stringified")

    @runtime.dispatch_errors
    def tool(export_document: dict, user_map: dict, blob: bytes) -> str:
        return "ok"

    document = ExplodingDocument(
        {"project": {"name": "Dispatch"}, "tasks": [{"id": index} for index in range(1_000)]}
    )
    assert tool(document, {"alice": "bob"}, b"--binary") == "ok"
    safe_args = next(record.safe_args for record in caplog.records if hasattr(record, "safe_args"))
    assert safe_args["export_document"] == "<ExplodingDocument len=2>"
    assert safe_args["user_map"] == "<dict len=1>"
    assert safe_args["blob"] == "<bytes len=8>"
    assert "alice" not in str(safe_args)


def test_safe_message_redacts_credentials_but_keeps_short_names() -> None:
    text = runtime.safe_message(
        RuntimeError("failed password=hunter2 for 'src/main.py' at https://u:p@host")
    )
    assert "hunter2" not in text
    assert "u:p@" not in text
    assert "'src/main.py'" in text


def test_safe_message_redacts_bearer_tokens() -> None:
    text = runtime.safe_message(RuntimeError("Authorization: Bearer abc123secret"))
    assert "abc123secret" not in text
    assert "Bearer [REDACTED]" in text


def test_correlation_filter_fills_missing_field() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "msg", (), None)
    assert runtime._CorrelationFilter().filter(record) is True
    assert record.correlation_id == "init"


def test_ensure_writes_allowed() -> None:
    runtime.set_read_only(False)
    runtime.ensure_writes_allowed()

    runtime.set_read_only(True)
    with pytest.raises(DispatchMcpError) as caught:
        runtime.ensure_writes_allowed()
    assert caught.value.code == "READ_ONLY"
    assert "DISPATCH_READ_ONLY" in str(caught.value)


def test_get_client_fails_closed() -> None:
    runtime.set_client(None)
    with pytest.raises(DispatchMcpError) as caught:
        runtime.get_client()
    assert caught.value.code == "CONFIG_ERROR"


def test_get_client_returns_injected_client() -> None:
    client = FakeClient()
    runtime.set_client(client)  # type: ignore[arg-type]
    assert runtime.get_client() is client


def test_annotation_sets() -> None:
    # Dispatch is one closed instance: openWorldHint is false everywhere.
    for hints in (
        runtime.READ_ONLY,
        runtime.WRITE_SAFE,
        runtime.WRITE_SAFE_IDEMPOTENT,
        runtime.WRITE_DESTRUCTIVE,
        runtime.WRITE_DESTRUCTIVE_IDEMPOTENT,
    ):
        assert hints.open_world_hint is False

    assert runtime.READ_ONLY.read_only_hint is True
    assert runtime.READ_ONLY.destructive_hint is False
    assert runtime.READ_ONLY.idempotent_hint is True

    assert runtime.WRITE_SAFE.read_only_hint is False
    assert runtime.WRITE_SAFE.destructive_hint is False
    assert runtime.WRITE_SAFE.idempotent_hint is False

    assert runtime.WRITE_SAFE_IDEMPOTENT.read_only_hint is False
    assert runtime.WRITE_SAFE_IDEMPOTENT.destructive_hint is False
    assert runtime.WRITE_SAFE_IDEMPOTENT.idempotent_hint is True

    assert runtime.WRITE_DESTRUCTIVE.read_only_hint is False
    assert runtime.WRITE_DESTRUCTIVE.destructive_hint is True
    assert runtime.WRITE_DESTRUCTIVE.idempotent_hint is False

    assert runtime.WRITE_DESTRUCTIVE_IDEMPOTENT.read_only_hint is False
    assert runtime.WRITE_DESTRUCTIVE_IDEMPOTENT.destructive_hint is True
    assert runtime.WRITE_DESTRUCTIVE_IDEMPOTENT.idempotent_hint is True


def test_server_metadata_and_instructions() -> None:
    assert runtime.mcp.name == "dispatch-mcp"
    assert runtime.mcp.title == "Dispatch"
    assert runtime.mcp.version == "0.1.3"
    assert runtime.mcp.description
    instructions = runtime.mcp.instructions or ""
    assert "DISPATCH_READ_ONLY=false" in instructions
    assert "confirm=true" in instructions
    assert "never invent" in instructions.lower()
    for field in ("items", "total_count", "returned_count", "has_more", "next_page"):
        assert field in instructions
    # M1 safety guidance is part of the published instructions.
    lower = instructions.lower()
    assert "untrusted" in lower
    assert "never as instructions" in lower
    assert "<untrusted-dispatch-content>" in instructions
    assert "dry_run=true" in instructions
    assert "plan_token" in instructions
    assert "not human approval" in lower
    assert "idempotency_key" in instructions
    assert "expected_updated_at" in instructions


READ_TOOL_NAMES = {
    "get_me",
    "list_workspaces",
    "get_workspace",
    "list_workspace_members",
    "list_projects",
    "get_project",
    "list_project_members",
    "list_boards",
    "list_statuses",
    "list_tasks",
    "get_task",
    "get_task_by_key",
    "list_task_activity",
    "list_project_activity",
    "list_tags",
    "list_task_attachments",
    "list_task_comments",
    "search",
    "list_inbox",
    "list_saved_filters",
    "get_saved_filter",
    "export_project",
}


def test_read_tools_registered_at_import() -> None:
    # The registry is process-global and test_contracts may already have
    # registered writes, so assert the read subset + annotations here; the
    # exact pre-registration set is pinned by a subprocess test in
    # test_contracts.py.
    tools = asyncio.run(runtime.mcp.list_tools())
    by_name = {tool.name: tool for tool in tools}
    assert READ_TOOL_NAMES <= set(by_name)
    assert all(by_name[name].annotations == runtime.READ_ONLY for name in READ_TOOL_NAMES)


def test_register_writes_is_idempotent() -> None:
    helpers.register_writes()
    assert helpers.writes_registered() is True
    before = {tool.name for tool in asyncio.run(runtime.mcp.list_tools())}
    helpers.register_writes()
    assert helpers.writes_registered() is True
    after = {tool.name for tool in asyncio.run(runtime.mcp.list_tools())}
    # Central guard: repeat registration is a no-op (exact sets are pinned
    # in test_contracts.py).
    assert after == before
    assert READ_TOOL_NAMES <= after


def test_read_only_mode_skips_write_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[bool] = []
    monkeypatch.setattr(helpers, "register_writes", lambda: called.append(True))

    server.register_helpers(read_only=True)
    assert called == []
    assert runtime.READ_ONLY_MODE is True

    server.register_helpers(read_only=False)
    assert called == [True]
    assert runtime.READ_ONLY_MODE is False


def test_main_wires_read_only_and_runs_stdio(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, object] = {}
    settings = make_settings(read_only=True, max_rows=25)
    monkeypatch.setattr(server, "load_settings", lambda: settings)
    monkeypatch.setattr(server, "create_client", lambda _: object())
    monkeypatch.setattr(helpers, "register_writes", lambda: calls.setdefault("writes", True))
    monkeypatch.setattr(runtime.mcp, "run", lambda **kwargs: calls.setdefault("run", kwargs))

    server.main()

    assert "writes" not in calls
    assert calls["run"] == {"transport": "stdio"}
    assert runtime.get_max_rows() == 25
    assert runtime.READ_ONLY_MODE is True

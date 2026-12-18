"""Plugin chain invariants, contexts and the six built-in plugins."""

from __future__ import annotations

import re
from dataclasses import replace

import pytest
from pydantic import SecretStr

from dispatch_client.client import DispatchClient
from dispatch_client.errors import ConfigurationError, NotFoundError, PluginError
from dispatch_client.operations import default_registry
from dispatch_client.plugins.base import (
    ErrorContext,
    Plugin,
    PluginChain,
    PluginIssue,
    PluginSlot,
    RequestContext,
    ResponseContext,
)
from dispatch_client.plugins.builtin import (
    AuthPlugin,
    CorrelationPlugin,
    IdempotencyPlugin,
    RedactionPlugin,
    RequestMetric,
    TelemetryPlugin,
    UrlGuardPlugin,
    is_valid_traceparent,
)
from dispatch_client.testing import FakeTransport, make_response

BASE_URL = "https://dispatch.example.com/api/v1"


class RecordingPlugin(Plugin):
    """A plugin that records which hook ran and can fail on demand."""

    def __init__(
        self,
        plugin_id: str,
        *,
        slot: PluginSlot = PluginSlot.OBSERVABILITY,
        protected: bool = False,
        best_effort: bool = False,
        calls: list[tuple[str, str]] | None = None,
        fail_in: str | None = None,
    ) -> None:
        self.id = plugin_id
        self.slot = slot
        self.protected = protected
        self.best_effort = best_effort
        self.calls = calls if calls is not None else []
        self.fail_in = fail_in

    def before_request(self, ctx: RequestContext) -> None:
        self.calls.append(("before", self.id))
        if self.fail_in == "before":
            raise RuntimeError(f"{self.id} exploded")

    def after_response(self, ctx: ResponseContext) -> None:
        self.calls.append(("after", self.id))
        if self.fail_in == "after":
            raise RuntimeError(f"{self.id} exploded")

    def on_error(self, ctx: ErrorContext) -> None:
        self.calls.append(("error", self.id))
        if self.fail_in == "error":
            raise RuntimeError(f"{self.id} exploded")


def request_context(
    operation_id: str = "tasks.get",
    *,
    operation=None,
    query: dict | None = None,
    body=None,
    idempotency_key: str | None = None,
    request_id: str | None = None,
) -> RequestContext:
    op = operation if operation is not None else default_registry().get(operation_id)
    return RequestContext(
        operation=op,
        base_url=BASE_URL,
        path=op.path.replace("{task_id}", "1").replace("{project_id}", "1"),
        headers={"Accept": "application/json"},
        query=query,
        body=body,
        idempotency_key=idempotency_key,
        request_id=request_id,
    )


def error_context(error: Exception | None = None) -> ErrorContext:
    return ErrorContext(
        operation=default_registry().get("tasks.get"),
        error=error or NotFoundError("task 1 does not exist", status=404),
        request_id="req-1",
        attempts=1,
        duration_ms=3.0,
        issues=[],
    )


def client_with(transport: FakeTransport, **kwargs) -> DispatchClient:
    return DispatchClient(
        "https://dispatch.example.com",
        SecretStr("super-secret-token"),
        transport=transport,
        **kwargs,
    )


# -- ordering ----------------------------------------------------------------


def test_build_orders_by_protected_slot_and_id() -> None:
    chain = PluginChain.build(
        [
            RecordingPlugin("telemetryish"),
            RecordingPlugin("idemish", slot=PluginSlot.IDEMPOTENCY),
            RecordingPlugin("correlationish", slot=PluginSlot.CORRELATION),
            RecordingPlugin("authish", slot=PluginSlot.AUTH, protected=True),
            RecordingPlugin("guardish", slot=PluginSlot.SECURITY, protected=True),
        ],
        required=frozenset(),
    )
    assert chain.plugin_ids() == (
        "guardish",
        "authish",
        "correlationish",
        "idemish",
        "telemetryish",
    )


def test_request_hooks_ascending_with_security_last_and_response_reversed() -> None:
    calls: list[tuple[str, str]] = []
    chain = PluginChain.build(
        [
            RecordingPlugin("obs", calls=calls),
            RecordingPlugin("corr", slot=PluginSlot.CORRELATION, calls=calls),
            RecordingPlugin("auth", slot=PluginSlot.AUTH, protected=True, calls=calls),
            RecordingPlugin("guard", slot=PluginSlot.SECURITY, protected=True, calls=calls),
        ]
    )
    ctx = request_context()
    chain.before_request(ctx)
    assert [name for _, name in calls] == ["auth", "corr", "obs", "guard"]

    calls.clear()
    chain.after_response(
        ResponseContext(
            operation=ctx.operation,
            status=200,
            headers={},
            request_id="req-1",
            attempts=1,
            duration_ms=1.0,
            data=None,
            issues=[],
        )
    )
    assert [name for _, name in calls] == ["obs", "corr", "auth", "guard"]


def test_error_hooks_run_in_reverse_and_never_raise() -> None:
    calls: list[tuple[str, str]] = []
    chain = PluginChain.build(
        [
            RecordingPlugin("obs", calls=calls, fail_in="error"),
            RecordingPlugin("corr", slot=PluginSlot.CORRELATION, calls=calls),
        ]
    )
    ctx = error_context()
    chain.on_error(ctx)
    assert [name for _, name in calls] == ["obs", "corr"]
    # the failing best-effort-ineligible hook is recorded as a note, not raised
    assert any("plugin 'obs' failed during on_error" in note for note in ctx.error.__notes__)


# -- build invariants ----------------------------------------------------------


def test_build_rejects_duplicate_ids() -> None:
    with pytest.raises(ConfigurationError, match="duplicate plugin id"):
        PluginChain.build([RecordingPlugin("same"), RecordingPlugin("same")])


def test_build_rejects_missing_required_plugin() -> None:
    with pytest.raises(ConfigurationError, match="required plugin\\(s\\) missing: guard"):
        PluginChain.build([RecordingPlugin("obs")], required=frozenset({"guard"}))


def test_build_rejects_protected_best_effort() -> None:
    with pytest.raises(ConfigurationError, match="cannot be best-effort"):
        PluginChain.build(
            [
                RecordingPlugin(
                    "guard",
                    slot=PluginSlot.SECURITY,
                    protected=True,
                    best_effort=True,
                )
            ]
        )


def test_build_rejects_consumer_plugin_in_reserved_slot() -> None:
    with pytest.raises(ConfigurationError, match="reserved AUTH slot"):
        PluginChain.build([RecordingPlugin("sneaky", slot=PluginSlot.AUTH)])


def test_build_rejects_empty_id() -> None:
    with pytest.raises(ConfigurationError, match="non-empty id"):
        PluginChain.build([RecordingPlugin("")])


# -- abort and best-effort semantics --------------------------------------------


def test_plugin_failure_aborts_before_send() -> None:
    transport = FakeTransport([make_response(200, {})])
    client = client_with(transport, plugins=[RecordingPlugin("breaker", fail_in="before")])
    with pytest.raises(PluginError) as excinfo:
        client.execute("tasks.get", path_params={"task_id": 1})
    assert excinfo.value.plugin_id == "breaker"
    assert transport.requests == []


def test_best_effort_failure_is_recorded_and_isolated() -> None:
    transport = FakeTransport([make_response(200, {"items": []})])
    client = client_with(
        transport,
        plugins=[RecordingPlugin("best-effort", best_effort=True, fail_in="before")],
    )
    result = client.execute("tasks.list", path_params={"project_id": 1})
    assert result.status == 200
    assert [issue.plugin_id for issue in result.plugin_issues] == ["best-effort"]
    assert "RuntimeError" in result.plugin_issues[0].message


def test_ordinary_plugin_failure_in_after_response_raises() -> None:
    transport = FakeTransport([make_response(200, {"items": []})])
    client = client_with(transport, plugins=[RecordingPlugin("late", fail_in="after")])
    with pytest.raises(PluginError) as excinfo:
        client.execute("tasks.list", path_params={"project_id": 1})
    assert excinfo.value.plugin_id == "late"


def test_client_always_keeps_the_protected_plugins() -> None:
    client = client_with(FakeTransport(), plugins=[])
    assert client._executor._chain.plugin_ids()[:2] == ("url_guard", "auth")


def test_client_cannot_replace_a_protected_plugin() -> None:
    with pytest.raises(ConfigurationError, match="duplicate plugin id 'auth'"):
        client_with(
            FakeTransport(),
            plugins=[AuthPlugin(SecretStr("other-token"))],
        )


def test_caller_plugin_replaces_a_non_protected_default() -> None:
    traceparent = "00-" + "1" * 32 + "-" + "2" * 16 + "-01"
    client = client_with(FakeTransport(), plugins=[CorrelationPlugin(traceparent=traceparent)])
    assert client._executor._chain.plugin_ids().count("correlation") == 1


def test_plugins_have_no_retry_api() -> None:
    for cls in (Plugin, PluginChain):
        assert not [name for name in dir(cls) if "retry" in name.lower()]


# -- URL re-validation after mutation -------------------------------------------


class RecordingGuard(Plugin):
    """A SECURITY plugin that records the URL it validates."""

    id = "url_guard"
    slot = PluginSlot.SECURITY
    protected = True

    def __init__(self) -> None:
        self.seen: list[str] = []

    def before_request(self, ctx: RequestContext) -> None:
        self.seen.append(ctx.url)


class QueryMutator(Plugin):
    id = "mutator"
    slot = PluginSlot.OBSERVABILITY

    def before_request(self, ctx: RequestContext) -> None:
        ctx.query.set("probe", "mutated")


def test_url_guard_sees_the_final_mutated_url() -> None:
    guard = RecordingGuard()
    chain = PluginChain.build([QueryMutator(), guard])
    chain.before_request(request_context())
    assert guard.seen == [f"{BASE_URL}/tasks/1?probe=mutated"]


# -- RequestContext -------------------------------------------------------------


def test_request_context_is_immutable_outside_the_mutators() -> None:
    ctx = request_context()
    with pytest.raises(AttributeError):
        ctx.path = "/evil"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        ctx.method = "POST"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        ctx.operation = default_registry().get("tasks.list")  # type: ignore[misc]
    with pytest.raises(AttributeError):
        ctx.headers = None  # type: ignore[misc]


def test_headers_set_replaces_case_insensitively() -> None:
    ctx = request_context()
    ctx.headers.set("Authorization", "Bearer one")
    ctx.headers.set("authorization", "Bearer two")
    assert [item for item in ctx.headers.items() if item[0].lower() == "authorization"] == [
        ("Authorization", "Bearer two")
    ]
    assert ctx.headers.get("AUTHORIZATION") == "Bearer two"


def test_headers_reject_injection() -> None:
    ctx = request_context()
    with pytest.raises(ConfigurationError, match="invalid header name"):
        ctx.headers.set("bad header", "x")
    with pytest.raises(ConfigurationError, match="control characters"):
        ctx.headers.set("X-Test", "value\r\nInjected: yes")


def test_query_encodes_booleans_lists_and_skips_none() -> None:
    ctx = request_context(
        query={"flag": True, "off": False, "tag": [1, 2], "skip": None, "q": "a b"}
    )
    assert ctx.url == (f"{BASE_URL}/tasks/1?flag=true&off=false&tag=1&tag=2&q=a+b")


def test_body_replace() -> None:
    ctx = request_context(body={"a": 1})
    ctx.body.replace({"b": 2})
    assert ctx.body.get() == {"b": 2}


def test_error_context_cannot_become_success() -> None:
    ctx = error_context()
    assert not hasattr(ctx, "succeed")
    assert not hasattr(ctx, "clear")
    ctx.add_detail("note", "safe")
    assert ctx.error.code == "not_found"
    assert ctx.details == {"note": "safe"}


def test_error_context_redacted_message_is_controlled() -> None:
    ctx = error_context()
    assert ctx.redacted_message is None
    with pytest.raises(ValueError, match="non-empty"):
        ctx.set_redacted_message("")
    ctx.set_redacted_message("safe copy")
    assert ctx.redacted_message == "safe copy"
    assert ctx.error.code == "not_found"


# -- AuthPlugin ------------------------------------------------------------------


def test_auth_sets_one_bearer_header() -> None:
    ctx = request_context()
    plugin = AuthPlugin(SecretStr("tok-123"))
    plugin.before_request(ctx)
    plugin.before_request(ctx)
    assert [item for item in ctx.headers.items() if item[0].lower() == "authorization"] == [
        ("Authorization", "Bearer tok-123")
    ]


def test_auth_rejects_non_secret_str() -> None:
    with pytest.raises(ConfigurationError, match="SecretStr"):
        AuthPlugin("plain-token")  # type: ignore[arg-type]


def test_auth_repr_never_contains_the_token() -> None:
    plugin = AuthPlugin(SecretStr("tok-123"))
    assert "tok-123" not in repr(plugin)
    assert "tok-123" not in str(plugin)


# -- CorrelationPlugin ------------------------------------------------------------


def test_correlation_uses_the_caller_request_id() -> None:
    ctx = request_context(request_id="caller-req")
    CorrelationPlugin().before_request(ctx)
    assert ctx.headers.get("X-Request-ID") == "caller-req"


def test_correlation_generates_a_uuid_hex_request_id() -> None:
    ctx = request_context()
    CorrelationPlugin().before_request(ctx)
    assert re.fullmatch(r"[0-9a-f]{32}", ctx.headers.get("X-Request-ID") or "")


def test_correlation_passes_a_valid_traceparent_through() -> None:
    traceparent = "00-" + "1" * 32 + "-" + "2" * 16 + "-01"
    ctx = request_context()
    ctx.headers.set("traceparent", traceparent)
    CorrelationPlugin().before_request(ctx)
    assert ctx.headers.get("traceparent") == traceparent


def test_correlation_uses_the_configured_traceparent() -> None:
    traceparent = "00-" + "3" * 32 + "-" + "4" * 16 + "-01"
    ctx = request_context()
    CorrelationPlugin(traceparent=traceparent).before_request(ctx)
    assert ctx.headers.get("traceparent") == traceparent


@pytest.mark.parametrize(
    "value",
    [
        "",
        "not-a-traceparent",
        "00-" + "0" * 32 + "-" + "2" * 16 + "-01",  # all-zero trace id
        "00-" + "1" * 32 + "-" + "0" * 16 + "-01",  # all-zero span id
        "ff-" + "1" * 32 + "-" + "2" * 16 + "-01",  # forbidden version
    ],
)
def test_correlation_never_invents_an_invalid_traceparent(value: str) -> None:
    assert is_valid_traceparent(value) is False
    ctx = request_context()
    CorrelationPlugin(traceparent=value).before_request(ctx)
    assert ctx.headers.get("traceparent") is None


def test_correlation_keeps_a_caller_supplied_invalid_traceparent_untouched() -> None:
    ctx = request_context()
    ctx.headers.set("traceparent", "garbage")
    CorrelationPlugin().before_request(ctx)
    assert ctx.headers.get("traceparent") == "garbage"


# -- IdempotencyPlugin ------------------------------------------------------------


def test_idempotency_injects_a_supplied_key() -> None:
    ctx = request_context("tasks.create", idempotency_key="key-1")
    IdempotencyPlugin().before_request(ctx)
    assert ctx.headers.get("Idempotency-Key") == "key-1"


def test_idempotency_is_silent_without_a_key_on_optional_operations() -> None:
    ctx = request_context("tasks.create")
    IdempotencyPlugin().before_request(ctx)
    assert ctx.headers.get("Idempotency-Key") is None


def test_idempotency_rejects_a_key_on_operations_that_do_not_accept_one() -> None:
    ctx = request_context("tasks.get", idempotency_key="key-1")
    with pytest.raises(ConfigurationError, match="does not accept"):
        IdempotencyPlugin().before_request(ctx)


@pytest.mark.parametrize("key", ["", "x" * 256])
def test_idempotency_validates_key_syntax(key: str) -> None:
    ctx = request_context("tasks.create", idempotency_key=key)
    with pytest.raises(ConfigurationError, match="1-255"):
        IdempotencyPlugin().before_request(ctx)


def test_idempotency_fails_closed_when_an_operation_requires_a_key() -> None:
    operation = replace(
        default_registry().get("tasks.create"),
        idempotency="required",  # type: ignore[arg-type]
    )
    ctx = request_context(operation=operation)
    with pytest.raises(ConfigurationError, match="requires an Idempotency-Key"):
        IdempotencyPlugin().before_request(ctx)


# -- RedactionPlugin --------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "leaked"),
    [
        ("Authorization: Bearer abc123", "abc123"),
        ("authorization=Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("Cookie: session=deadbeef", "deadbeef"),
        ("token=supersecretvalue", "supersecretvalue"),
        ("api_key: sk-live-1234567890", "sk-live-1234567890"),
        ("ghp_abcdefghijklmnopqrstuvwxyz", "ghp_abcdefghijklmnopqrstuvwxyz"),
    ],
)
def test_redaction_scrubs_token_like_strings(text: str, leaked: str) -> None:
    redacted = RedactionPlugin().redact(text)
    assert leaked not in redacted
    assert "[REDACTED]" in redacted


def test_redaction_removes_configured_secrets_longest_first() -> None:
    plugin = RedactionPlugin(secrets=[SecretStr("short"), "a-much-longer-secret"])
    assert plugin.redact("x a-much-longer-secret y short z") == "x [REDACTED] y [REDACTED] z"


def test_redaction_prepares_a_redacted_message_and_details() -> None:
    error = NotFoundError("leaked token=abc123", status=404)
    ctx = error_context(error)
    ctx.add_detail("echo", "token=abc123")
    RedactionPlugin().on_error(ctx)
    assert ctx.error is error
    # the plugin never mutates the error itself: the executor applies the
    # redacted copy after every hook ran
    assert error.message == "leaked token=abc123"
    assert "abc123" not in ctx.redacted_message  # type: ignore[operator]
    assert ctx.redacted_message.startswith("leaked")  # type: ignore[union-attr]
    assert "abc123" not in ctx.details["echo"]
    assert "abc123" not in ctx.details["error_message"]
    assert ctx.details["error_message"].startswith("leaked")


# -- TelemetryPlugin ----------------------------------------------------------------


def test_telemetry_emits_one_metric_on_success() -> None:
    metrics: list[RequestMetric] = []
    plugin = TelemetryPlugin(metrics.append)
    plugin.after_response(
        ResponseContext(
            operation=default_registry().get("tasks.get"),
            status=200,
            headers={},
            request_id="req-1",
            attempts=2,
            duration_ms=12.5,
            data=None,
            issues=[],
        )
    )
    assert metrics == [
        RequestMetric(
            operation_id="tasks.get",
            method="GET",
            status=200,
            duration_ms=12.5,
            attempts=2,
            error_code=None,
            request_id="req-1",
        )
    ]


def test_telemetry_emits_one_metric_on_error() -> None:
    metrics: list[RequestMetric] = []
    plugin = TelemetryPlugin(metrics.append)
    plugin.on_error(error_context())
    assert metrics[0].status == 404
    assert metrics[0].error_code == "not_found"
    assert metrics[0].request_id == "req-1"


def test_telemetry_redacts_server_controlled_strings() -> None:
    metrics: list[RequestMetric] = []
    plugin = TelemetryPlugin(metrics.append, redact=lambda text: text.replace("secret", "?"))
    plugin.on_error(
        ErrorContext(
            operation=default_registry().get("tasks.get"),
            error=NotFoundError("x", code="secret-code", status=404),
            request_id="secret-request",
            attempts=1,
            duration_ms=1.0,
            issues=[],
        )
    )
    assert metrics[0].error_code == "?-code"
    assert metrics[0].request_id == "?-request"


def test_telemetry_callback_failure_is_isolated_as_a_plugin_issue() -> None:
    def explode(metric: RequestMetric) -> None:
        raise RuntimeError("metrics backend down")

    chain = PluginChain.build([TelemetryPlugin(explode)])
    ctx = ResponseContext(
        operation=default_registry().get("tasks.get"),
        status=200,
        headers={},
        request_id=None,
        attempts=1,
        duration_ms=1.0,
        data=None,
        issues=[],
    )
    chain.after_response(ctx)
    assert ctx.plugin_issues == (PluginIssue("telemetry", "RuntimeError: metrics backend down"),)


# -- UrlGuardPlugin ------------------------------------------------------------------


def test_url_guard_accepts_the_configured_origin() -> None:
    guard = UrlGuardPlugin(BASE_URL)
    guard.validate_url(f"{BASE_URL}/tasks/1")


def test_url_guard_rejects_off_origin_urls() -> None:
    guard = UrlGuardPlugin(BASE_URL)
    with pytest.raises(ConfigurationError, match="leaves the configured origin"):
        guard.validate_url("https://evil.example.com/api/v1/tasks/1")
    with pytest.raises(ConfigurationError, match="leaves the configured origin"):
        guard.validate_url("https://dispatch.example.com:8443/api/v1/tasks/1")
    with pytest.raises(ConfigurationError, match="leaves the configured origin"):
        guard.validate_url("http://dispatch.example.com/api/v1/tasks/1")


def test_url_guard_rejects_userinfo() -> None:
    guard = UrlGuardPlugin(BASE_URL)
    with pytest.raises(ConfigurationError, match="userinfo"):
        guard.validate_url("https://user:pass@dispatch.example.com/api/v1/tasks/1")
    with pytest.raises(ConfigurationError, match="userinfo"):
        UrlGuardPlugin("https://user:pass@dispatch.example.com")


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "localhost",
        "10.0.0.8",
        "192.168.1.10",
        "172.16.0.1",
        "169.254.169.254",
        "[::1]",
        "[fd00:ec2::254]",
        "metadata.google.internal",
    ],
)
def test_url_guard_blocks_non_public_hosts(host: str) -> None:
    with pytest.raises(ConfigurationError):
        UrlGuardPlugin(f"https://{host}/api/v1")


def test_url_guard_allows_private_networks_when_explicitly_opted_in() -> None:
    guard = UrlGuardPlugin("https://127.0.0.1:8443/api/v1", allow_private_network=True)
    guard.validate_url("https://127.0.0.1:8443/api/v1/tasks/1")


def test_url_guard_blocks_private_network_by_default() -> None:
    with pytest.raises(ConfigurationError, match="non-public address"):
        UrlGuardPlugin("https://127.0.0.1:8443/api/v1")


def test_url_guard_rejects_non_http_schemes() -> None:
    with pytest.raises(ConfigurationError, match="absolute http"):
        UrlGuardPlugin("ftp://dispatch.example.com/api/v1")


def test_url_guard_is_protected() -> None:
    assert UrlGuardPlugin.protected is True
    assert UrlGuardPlugin.slot is PluginSlot.SECURITY


@pytest.mark.parametrize(
    "host",
    ["2130706433", "127.1", "0177.0.0.1", "0x7f000001", "127.0.0.01"],
)
def test_url_guard_blocks_non_canonical_numeric_ipv4_forms(host: str) -> None:
    def must_not_resolve(_hostname: str) -> tuple[str, ...]:
        raise AssertionError("numeric hosts must not be resolved")

    with pytest.raises(ConfigurationError, match="non-canonical"):
        UrlGuardPlugin(f"https://{host}/api/v1", resolver=must_not_resolve)


@pytest.mark.parametrize(
    "host",
    ["localtest.me", "private.example.com", "internal.dispatch"],
)
def test_url_guard_blocks_hostnames_that_resolve_private(host: str) -> None:
    def resolver(name: str) -> tuple[str, ...]:
        assert name == host
        return ("127.0.0.1",)

    with pytest.raises(ConfigurationError, match="non-public address"):
        UrlGuardPlugin(f"https://{host}/api/v1", resolver=resolver)


def test_url_guard_requires_every_resolved_address_to_be_public() -> None:
    def resolver(_hostname: str) -> tuple[str, ...]:
        return ("93.184.216.34", "10.0.0.5")

    with pytest.raises(ConfigurationError, match="10.0.0.5"):
        UrlGuardPlugin("https://dual.example.com/api/v1", resolver=resolver)

    def mapped_resolver(_hostname: str) -> tuple[str, ...]:
        return ("::ffff:127.0.0.1",)

    with pytest.raises(ConfigurationError, match="non-public address"):
        UrlGuardPlugin("https://mapped.example.com/api/v1", resolver=mapped_resolver)


def test_url_guard_accepts_public_resolved_hostnames() -> None:
    calls: list[str] = []

    def resolver(hostname: str) -> tuple[str, ...]:
        calls.append(hostname)
        return ("93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946")

    guard = UrlGuardPlugin("https://public.example.com/api/v1", resolver=resolver)
    guard.validate_url("https://public.example.com/api/v1/tasks/1")
    assert calls == ["public.example.com", "public.example.com"]


def test_url_guard_resolution_failure_and_empty_answers_fail_closed() -> None:
    import socket

    def broken(_hostname: str) -> tuple[str, ...]:
        raise socket.gaierror("dns down")

    with pytest.raises(ConfigurationError, match="could not resolve"):
        UrlGuardPlugin("https://unresolved.example.com/api/v1", resolver=broken)

    def empty(_hostname: str) -> tuple[str, ...]:
        return ()

    with pytest.raises(ConfigurationError, match="could not resolve"):
        UrlGuardPlugin("https://empty.example.com/api/v1", resolver=empty)


def test_url_guard_re_resolves_each_validation_and_catches_rebinding() -> None:
    answers = ["93.184.216.34"]

    def resolver(_hostname: str) -> tuple[str, ...]:
        return tuple(answers)

    guard = UrlGuardPlugin("https://rebind.example.com/api/v1", resolver=resolver)
    guard.validate_url("https://rebind.example.com/api/v1/tasks/1")
    answers[:] = ["127.0.0.1"]
    with pytest.raises(ConfigurationError, match="non-public address"):
        guard.validate_url("https://rebind.example.com/api/v1/tasks/1")


def test_url_guard_private_opt_in_skips_resolution() -> None:
    def resolver(_hostname: str) -> tuple[str, ...]:
        raise AssertionError("explicit private-network opt-in must not resolve")

    guard = UrlGuardPlugin(
        "https://private.example.com/api/v1",
        allow_private_network=True,
        resolver=resolver,
    )
    guard.validate_url("https://private.example.com/api/v1/tasks/1")


def test_operation_view_matches_the_operation_fields() -> None:
    from dataclasses import fields
    from typing import get_protocol_members

    from dispatch_client.plugins.base import OperationView
    from dispatch_client.registry import Operation

    assert get_protocol_members(OperationView) == {field.name for field in fields(Operation)}

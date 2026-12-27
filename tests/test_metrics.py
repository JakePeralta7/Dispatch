"""Prometheus /metrics: RED templates, runtime collectors, domain gauge.

The registry is process-global and counters are cumulative across the whole
suite (every test builds a fresh app against the same registry), so counter
assertions are deltas between two scrapes taken inside one test.
"""

from __future__ import annotations

import asyncio
import re
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from quoin_metrics import MetricsMiddleware as SharedMetricsMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocket

import app.main as main_module
import app.metrics as metrics
from app.config import Settings
from app.main import create_app
from app.metrics import route_template
from tests.api_helpers import create_user

# prometheus_client's ProcessCollector reads /proc, so process_* series only
# exist on platforms that provide it (Linux in CI/production; not Windows).
_HAS_PROC = Path("/proc/self/stat").exists()
ROOT = Path(__file__).resolve().parents[1]

# Label values may contain braces (route templates like {task_id}), so the
# label block is matched as quoted strings, never as a naive [^}]* run.
_COUNTER_LINE = re.compile(
    r'^dispatch_http_requests_total\{((?:\w+="[^"]*"(?:,\w+="[^"]*")*))\}'
    r"\s+([0-9.eE+-]+)$",
    re.MULTILINE,
)
_LABELS = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')
_GAUGE_LINE = re.compile(r"^dispatch_realtime_connections\s+([0-9.eE+-]+)$", re.MULTILINE)


def _counter_value(text: str, *, method: str, route: str, status: str) -> float:
    for match in _COUNTER_LINE.finditer(text):
        labels = dict(_LABELS.findall(match.group(1)))
        if labels == {"method": method, "route": route, "status": status}:
            return float(match.group(2))
    return 0.0


def _unmatched_total(text: str) -> float:
    total = 0.0
    for match in _COUNTER_LINE.finditer(text):
        labels = dict(_LABELS.findall(match.group(1)))
        if labels.get("route") == metrics.UNMATCHED_ROUTE:
            total += float(match.group(2))
    return total


def _gauge_value(text: str) -> float:
    match = _GAUGE_LINE.search(text)
    assert match is not None, "dispatch_realtime_connections series missing"
    return float(match.group(1))


def _middleware(app: ASGIApp, templates: tuple[str, ...] = ()) -> SharedMetricsMiddleware:
    return metrics.MetricsMiddleware(app, templates=templates)


_HISTOGRAM_COUNT_LINE = re.compile(
    r"^dispatch_http_request_duration_seconds_count"
    r'\{((?:\w+="[^"]*"(?:,\w+="[^"]*")*))\}\s+([0-9.eE+-]+)$',
    re.MULTILINE,
)


def _histogram_count_value(text: str, *, method: str, route: str) -> float:
    for match in _HISTOGRAM_COUNT_LINE.finditer(text):
        labels = dict(_LABELS.findall(match.group(1)))
        if labels == {"method": method, "route": route}:
            return float(match.group(2))
    return 0.0


async def _scrape(client: httpx.AsyncClient) -> str:
    # No login required: Prometheus scrapers do not authenticate.
    response = await client.get("/metrics")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == CONTENT_TYPE_LATEST
    return response.text


async def test_metrics_serves_red_process_and_domain_series(client: httpx.AsyncClient) -> None:
    await client.get("/healthz")
    text = await _scrape(client)

    assert "# HELP dispatch_http_requests_total" in text
    assert "# HELP dispatch_http_request_duration_seconds " in text
    assert "# HELP dispatch_realtime_connections " in text
    assert _counter_value(text, method="GET", route="/healthz", status="200") >= 1

    # Platform and GC collectors render on every platform; the process
    # collector only where /proc exists (Linux CI/production containers).
    assert "# HELP python_info Python platform information" in text
    assert "# HELP python_gc_objects_collected_total " in text
    if _HAS_PROC:
        assert "# HELP process_resident_memory_bytes " in text
        assert "# HELP process_cpu_seconds_total " in text
        assert "process_resident_memory_bytes " in text

    # A fresh app has no live sockets; the scrape refreshes the gauge to 0.
    assert _gauge_value(text) == 0.0
    assert "Duplicated timeseries" not in text


async def test_scraping_metrics_does_not_count_itself(client: httpx.AsyncClient) -> None:
    await _scrape(client)
    await _scrape(client)
    text = await _scrape(client)
    assert _counter_value(text, method="GET", route="/metrics", status="200") == 0.0
    assert 'route="/metrics"' not in text


async def test_id_bearing_routes_collapse_to_one_template_series(
    session_factory, authed_client
) -> None:
    async with session_factory() as db:
        user = await create_user(db, "metrics-user")
    async with authed_client(user) as ac:
        before = _counter_value(
            await _scrape(ac), method="GET", route="/api/v1/tasks/{task_id}", status="404"
        )
        # Two different ids must land on the single template series.
        assert (await ac.get("/api/v1/tasks/987654321")).status_code == 404
        assert (await ac.get("/api/v1/tasks/123456789")).status_code == 404
        text = await _scrape(ac)
    after = _counter_value(text, method="GET", route="/api/v1/tasks/{task_id}", status="404")
    assert after - before == 2
    assert 'route="/api/v1/tasks/987654321"' not in text
    assert 'route="/api/v1/tasks/123456789"' not in text


async def test_unknown_path_uses_bounded_unmatched_fallback(client: httpx.AsyncClient) -> None:
    before = _unmatched_total(await _scrape(client))
    response = await client.get("/no-such-page-xyz")
    # SPA index when a frontend build is present, JSON 404 otherwise; both
    # are unmatched-routed traffic under the one bounded fallback label.
    assert response.status_code in (200, 404)
    text = await _scrape(client)
    assert _unmatched_total(text) - before == 1
    assert 'route="/no-such-page-xyz"' not in text


def test_route_template_resolution_handles_guard_blocked_shape(app) -> None:
    # A setup/CSRF guard rejection short-circuits before routing, so
    # scope["route"] is absent; the known-template segment match must
    # still yield the full template instead of the raw id-bearing path.
    templates = main_module._route_templates(app)
    scope: dict[str, Any] = {"type": "http", "method": "GET", "path": "/api/v1/tasks/42"}
    assert route_template(scope, templates) == "/api/v1/tasks/{task_id}"
    scope["path"] = "/api/v1/definitely-not-a-route"
    assert route_template(scope, templates) == metrics.UNMATCHED_ROUTE


def test_custom_route_resolver_matches_dispatch_route_template() -> None:
    from quoin_metrics import route_template as shared_route_template

    templates = (
        "/api/v1/tasks/{task_id}",
        "/api/v1/tasks/{task_id}/comments",
        "/api/v1/files/{file_path:path}",
        "/a/{x}",
        "/a/b",
        "/tie/{y}",
        "/tie/{x}",
        "/healthz",
    )
    resolver = metrics.make_route_resolver(templates)
    cases: list[tuple[dict[str, Any], str]] = [
        ({"path": "/api/v1/tasks/42"}, "/api/v1/tasks/{task_id}"),
        ({"path": "/api/v1/tasks/42/comments"}, "/api/v1/tasks/{task_id}/comments"),
        ({"path": "/api/v1/tasks/42/"}, "/api/v1/tasks/{task_id}"),
        ({"path": "/api/v1/files/a"}, "/api/v1/files/{file_path:path}"),
        ({"path": "/api/v1/files/a/b/c.txt"}, "/api/v1/files/{file_path:path}"),
        ({"path": "/a/b"}, "/a/b"),
        ({"path": "/tie/z"}, "/tie/{x}"),
        ({"path": "/healthz"}, "/healthz"),
        ({"path": "/api/v1/files"}, metrics.UNMATCHED_ROUTE),
        (
            {
                "path": "/api/v1/tasks/42",
                "route": SimpleNamespace(path="/tasks/{task_id}"),
            },
            "/api/v1/tasks/{task_id}",
        ),
        (
            {"path": "/api/v1/tasks/42", "route": SimpleNamespace(path="/healthz")},
            "/healthz",
        ),
        (
            {"path": "/runtime/docs", "route": SimpleNamespace(path="/runtime/docs")},
            "/runtime/docs",
        ),
    ]
    for scope, expected in cases:
        assert resolver(scope) == expected, scope
        assert route_template(scope, templates) == expected, scope

    # For a scope whose route path is already a full template, the custom
    # resolver agrees with the package default resolver.
    scope = {
        "path": "/api/v1/tasks/42",
        "route": SimpleNamespace(path="/api/v1/tasks/{task_id}"),
    }
    assert resolver(scope) == shared_route_template(scope)


async def test_route_resolver_failure_is_fail_open() -> None:
    sent: list[Message] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    async def send(message: Message) -> None:
        sent.append(message)

    def boom(scope: Scope) -> str:
        raise RuntimeError("resolver exploded")

    middleware = SharedMetricsMiddleware(inner, metrics.HTTP_METRICS, route_resolver=boom)
    await middleware({"type": "http", "method": "GET", "path": "/anything"}, receive, send)
    assert [message["type"] for message in sent] == [
        "http.response.start",
        "http.response.body",
    ]


class _FakeWebSocket:
    async def send_json(self, data: object) -> None:
        pass


async def test_domain_gauge_reflects_live_realtime_connections(client, app) -> None:
    manager = app.state.ws_manager
    connection = manager.new_connection(cast(WebSocket, _FakeWebSocket()), user_id=1)
    await manager.register(connection)
    try:
        assert _gauge_value(await _scrape(client)) == 1.0
    finally:
        await manager.remove(connection)
    await asyncio.sleep(0)  # let the cancelled sender task unwind
    assert _gauge_value(await _scrape(client)) == 0.0


def test_register_runtime_collectors_is_idempotent() -> None:
    registry = CollectorRegistry(auto_describe=True)
    metrics.register_runtime_collectors(registry)
    metrics.register_runtime_collectors(registry)
    text = generate_latest(registry).decode()
    assert text.count("# HELP python_info ") == 1
    assert text.count("# HELP python_gc_objects_collected_total ") == 1
    if _HAS_PROC:
        assert text.count("# HELP process_resident_memory_bytes ") == 1

    # The module registry (what /metrics serves) is equally guarded:
    # repeated registration and repeated app creation never duplicate.
    metrics.register_runtime_collectors()
    metrics.register_runtime_collectors()
    module_text = generate_latest(metrics.REGISTRY).decode()
    assert module_text.count("# HELP python_info ") == 1
    assert "Duplicated timeseries" not in module_text


async def test_repeated_app_creation_serves_metrics_without_duplicates() -> None:
    settings = Settings(
        database_url="postgresql+asyncpg://dispatch:dispatch@localhost:5432/dispatch_test"
    )
    for _ in range(2):
        extra_app = create_app(settings)
        transport = httpx.ASGITransport(app=extra_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            text = await _scrape(ac)
        assert text.count("# HELP python_info ") == 1
        assert text.count("# HELP dispatch_http_requests_total ") == 1
        if _HAS_PROC:
            assert text.count("# HELP process_resident_memory_bytes ") == 1


async def test_recording_failure_does_not_break_requests(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    # Fault injection at the shared middleware recording seam: the shared
    # middleware's fail-open guard must still serve the request.
    original_record = metrics.HTTP_METRICS.record
    monkeypatch.setattr(metrics.HTTP_METRICS, "record", boom)
    assert (await client.get("/healthz")).status_code == 200

    # Fault injection at the collector seam: the shared record itself is
    # fail-open, so a broken counter cannot break the request either.
    monkeypatch.setattr(metrics.HTTP_METRICS, "record", original_record)
    monkeypatch.setattr(metrics.HTTP_REQUESTS_TOTAL, "labels", boom)
    assert (await client.get("/healthz")).status_code == 200


async def test_gauge_refresh_failure_still_serves_scrape(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(connection_count: int) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(main_module, "refresh_realtime_connections", boom)
    text = await _scrape(client)
    assert "# HELP dispatch_realtime_connections " in text


async def test_websocket_scopes_pass_through_unrecorded() -> None:
    seen: list[str] = []

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(str(scope["type"]))

    async def receive() -> Message:
        return {"type": "websocket.connect"}

    async def send(message: Message) -> None:
        pass

    app: ASGIApp = inner
    middleware = _middleware(app)
    await middleware({"type": "websocket", "path": "/api/v1/ws"}, receive, send)
    assert seen == ["websocket"]


async def test_unknown_methods_collapse_to_single_other_series() -> None:
    # Sender-supplied method tokens are unbounded input to an
    # outermost/pre-auth middleware: two distinct custom methods (each a
    # 405 from the fake inner app) must collapse into ONE OTHER series on
    # both the counter and the histogram, never minting per-token series.
    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 405, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    async def send(message: Message) -> None:
        pass

    app: ASGIApp = inner
    middleware = _middleware(app, templates=("/healthz",))

    def rendered() -> str:
        return generate_latest(metrics.REGISTRY).decode()

    before_other = _counter_value(rendered(), method="OTHER", route="/healthz", status="405")
    before_hist = _histogram_count_value(rendered(), method="OTHER", route="/healthz")
    for custom_method in ("FOOONE123", "FOOTWO456"):
        await middleware(
            {"type": "http", "method": custom_method, "path": "/healthz"}, receive, send
        )
    text = rendered()
    assert _counter_value(text, method="OTHER", route="/healthz", status="405") - before_other == 2
    assert _histogram_count_value(text, method="OTHER", route="/healthz") - before_hist == 2
    other_lines = [
        line
        for line in text.splitlines()
        if line.startswith("dispatch_http_requests_total{")
        and 'method="OTHER"' in line
        and 'route="/healthz"' in line
        and 'status="405"' in line
    ]
    assert len(other_lines) == 1
    assert 'method="FOOONE123"' not in text
    assert 'method="FOOTWO456"' not in text

    # Known methods pass through unchanged (sender casing is normalized).
    before_get = _counter_value(text, method="GET", route="/healthz", status="405")
    await middleware({"type": "http", "method": "get", "path": "/healthz"}, receive, send)
    assert (
        _counter_value(rendered(), method="GET", route="/healthz", status="405") - before_get == 1
    )


def test_metric_label_names_remain_bounded() -> None:
    # Read the rendered registry directly (same bytes the endpoint serves).
    text = generate_latest(metrics.REGISTRY).decode()
    allowed = {"method", "route", "status", "le"}
    for line in text.splitlines():
        if not line.startswith("dispatch_") or "{" not in line:
            continue
        names = {name for name, _value in _LABELS.findall(line)}
        assert names <= allowed, (line, names)


def test_quoin_metrics_pin_and_lock() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "quoin-metrics==0.2.0" in project["project"]["dependencies"]
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {entry["name"]: entry["version"] for entry in lock["package"]}
    assert locked["quoin-metrics"] == "0.2.0"


def test_shared_http_metrics_pair_preserves_dispatch_series() -> None:
    from quoin_metrics import FLEET_BUCKETS, HttpMetrics

    assert isinstance(metrics.HTTP_METRICS, HttpMetrics)
    assert metrics.HTTP_REQUESTS_TOTAL is metrics.HTTP_METRICS.requests
    assert metrics.HTTP_REQUEST_DURATION_SECONDS is metrics.HTTP_METRICS.duration
    metrics.record_http_request("GET", "/parity-check", 200, 0.01)
    text = generate_latest(metrics.REGISTRY).decode()
    lines = text.splitlines()
    assert "# HELP dispatch_http_requests_total Total HTTP requests" in text
    assert "# TYPE dispatch_http_requests_total counter" in text
    assert any(
        line.startswith(
            'dispatch_http_requests_total{method="GET",route="/parity-check",status="200"} '
        )
        for line in lines
    )
    assert any(
        line.startswith(
            'dispatch_http_request_duration_seconds_count{method="GET",route="/parity-check"} '
        )
        for line in lines
    )
    for bucket in FLEET_BUCKETS:
        assert any(
            line.startswith(
                "dispatch_http_request_duration_seconds_bucket"
                f'{{le="{bucket}",method="GET",route="/parity-check"}} '
            )
            for line in lines
        ), bucket


def test_render_metrics_is_the_shared_render() -> None:
    from quoin_metrics import render

    body, content_type = metrics.render_metrics()
    shared_body, shared_content_type = render(metrics.REGISTRY)
    assert content_type == shared_content_type
    # Runtime collectors (process CPU/memory, GC) tick between two renders,
    # so only the host-owned dispatch_* series are compared byte for byte.
    host_lines = [line for line in body.decode().splitlines() if line.startswith("dispatch_")]
    shared_host_lines = [
        line for line in shared_body.decode().splitlines() if line.startswith("dispatch_")
    ]
    assert host_lines == shared_host_lines


async def test_middleware_uses_dispatch_full_template_for_included_router_scope() -> None:
    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        scope["route"] = SimpleNamespace(path="/tasks/{task_id}")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    async def send(message: Message) -> None:
        pass

    middleware = _middleware(inner, templates=("/api/v1/tasks/{task_id}",))
    before = _counter_value(
        generate_latest(metrics.REGISTRY).decode(),
        method="GET",
        route="/api/v1/tasks/{task_id}",
        status="200",
    )
    await middleware({"type": "http", "method": "GET", "path": "/api/v1/tasks/42"}, receive, send)
    text = generate_latest(metrics.REGISTRY).decode()
    after = _counter_value(text, method="GET", route="/api/v1/tasks/{task_id}", status="200")
    assert after - before == 1
    assert 'route="/tasks/{task_id}"' not in text


async def test_middleware_records_500_and_reraises() -> None:
    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        raise RuntimeError("boom")

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    async def send(message: Message) -> None:
        pass

    middleware = _middleware(inner, templates=("/explode",))
    before = _counter_value(
        generate_latest(metrics.REGISTRY).decode(),
        method="GET",
        route="/explode",
        status="500",
    )
    with pytest.raises(RuntimeError, match="boom"):
        await middleware({"type": "http", "method": "GET", "path": "/explode"}, receive, send)
    after = _counter_value(
        generate_latest(metrics.REGISTRY).decode(),
        method="GET",
        route="/explode",
        status="500",
    )
    assert after - before == 1


async def test_duration_recorded_at_response_start_before_body() -> None:
    release = asyncio.Event()

    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await release.wait()
        await send({"type": "http.response.body", "body": b""})

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    async def send(message: Message) -> None:
        pass

    middleware = _middleware(inner, templates=("/stream",))
    before = _histogram_count_value(
        generate_latest(metrics.REGISTRY).decode(), method="GET", route="/stream"
    )
    task = asyncio.ensure_future(
        middleware({"type": "http", "method": "GET", "path": "/stream"}, receive, send)
    )
    for _ in range(10):
        if (
            _histogram_count_value(
                generate_latest(metrics.REGISTRY).decode(), method="GET", route="/stream"
            )
            - before
            == 1
        ):
            break
        await asyncio.sleep(0)
    # The observation exists while the body is still blocked: time to first
    # byte, not time to last body chunk.
    assert (
        _histogram_count_value(
            generate_latest(metrics.REGISTRY).decode(), method="GET", route="/stream"
        )
        - before
        == 1
    )
    release.set()
    await task

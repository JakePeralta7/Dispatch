"""Prometheus metrics: HTTP RED, process collectors, one domain gauge.

Labels are bounded by construction: the ``route`` label is always a route
TEMPLATE (e.g. ``/api/v1/tasks/{task_id}``) resolved from the known template
set, never a raw path, id, or user input; unmatched requests collapse to the
single ``unmatched`` fallback. ``method`` is the HTTP verb and ``status`` the
numeric response code, both drawn from small finite sets.

The process/platform/GC collectors are attached explicitly to the custom
``REGISTRY`` served at ``/metrics`` (Plogger T66c pattern) rather than the
prometheus_client default registry, so a scrape never double-serves
default-registry duplicates and re-imports/app-factory reuse cannot register
them twice. Dispatch is a single app process by design (compose pins
``replicas: 1``; the realtime bus is in-process), so the default in-process
collectors are correct: multiprocess mode (``PROMETHEUS_MULTIPROC_DIR``) is
intentionally not configured or supported, and each scrape reads the serving
process's own statistics.

Instrumentation is fail-open: recording failures are swallowed (debug log)
so metrics can never break request handling. The one exception is the
``/metrics`` scrape itself: if rendering the registry fails, that scrape may
500, while normal requests still serve.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from threading import Lock
from weakref import WeakSet

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    GCCollector,
    Histogram,
    PlatformCollector,
    ProcessCollector,
    generate_latest,
)
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("dispatch.metrics")

METRICS_PATH = "/metrics"
UNMATCHED_ROUTE = "unmatched"

# auto_describe is required for the platform and GC collectors: they only
# implement collect(), not describe(), so the registry discovers their series
# by collecting once at registration (and rejects duplicate names).
REGISTRY = CollectorRegistry(auto_describe=True)

_runtime_collector_registries: WeakSet[CollectorRegistry] = WeakSet()
_runtime_collector_lock = Lock()


def register_runtime_collectors(registry: CollectorRegistry = REGISTRY) -> None:
    """Attach process/platform/GC collectors to ``registry`` once.

    Idempotent per registry: re-importing/reloading the module or reusing the
    app factory never registers duplicate collectors or timeseries.
    """
    with _runtime_collector_lock:
        if registry in _runtime_collector_registries:
            return
        ProcessCollector(registry=registry)
        PlatformCollector(registry=registry)
        GCCollector(registry=registry)
        _runtime_collector_registries.add(registry)


register_runtime_collectors()

HTTP_REQUESTS_TOTAL = Counter(
    "dispatch_http_requests_total",
    "Total HTTP requests",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "dispatch_http_request_duration_seconds",
    "HTTP request duration in seconds (time to response start)",
    ["method", "route"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
    registry=REGISTRY,
)
# The one domain gauge: live realtime connections in this process. Read
# synchronously from WsManager.connection_count at scrape time (an O(1) set
# length) -- genuinely live state with no polling thread and no labels.
REALTIME_CONNECTIONS = Gauge(
    "dispatch_realtime_connections",
    "Live realtime WebSocket connections in this process",
    registry=REGISTRY,
)


# The method label is whitelisted at this single recording seam, which both
# RED series share: the middleware is outermost/pre-auth, so a
# sender-supplied scope method must never mint a series of its own. Known
# methods pass through after uppercasing (ASGI methods are conventionally
# uppercase; normalizing keeps the set closed regardless of sender casing);
# anything else, including empty, collapses to OTHER.
KNOWN_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
OTHER_METHOD = "OTHER"


def _bounded_method(method: str) -> str:
    normalized = (method or "").upper()
    return normalized if normalized in KNOWN_METHODS else OTHER_METHOD


def record_http_request(method: str, route: str, status: int, duration: float) -> None:
    """Record one RED observation. Fail-open: never raises to the caller.

    ``method`` is whitelisted via :func:`_bounded_method` (uppercased;
    unknown/empty -> ``OTHER``) so the label set stays finite.
    """
    bounded_method = _bounded_method(method)
    try:
        HTTP_REQUESTS_TOTAL.labels(method=bounded_method, route=route, status=str(status)).inc()
        HTTP_REQUEST_DURATION_SECONDS.labels(method=bounded_method, route=route).observe(duration)
    except Exception:  # noqa: BLE001 - metrics degrade, requests still serve
        logger.debug("http metrics recording failed", exc_info=True)


def refresh_realtime_connections(connection_count: int) -> None:
    """Publish the live realtime connection count. Fail-open: never raises."""
    try:
        REALTIME_CONNECTIONS.set(max(0, connection_count))
    except Exception:  # noqa: BLE001 - metrics degrade, scrapes still serve
        logger.debug("realtime gauge refresh failed", exc_info=True)


def render_metrics() -> tuple[bytes, str]:
    """Render the registry in Prometheus text format with its content type.

    Unlike recording, a failure here propagates: a broken ``/metrics``
    scrape itself may 500 (normal request handling is unaffected).
    """
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST


def _literal_segment_count(template: str) -> int:
    return sum(
        1 for seg in template.split("/") if seg and not (seg.startswith("{") and seg.endswith("}"))
    )


def _template_matches(template: str, path_segments: Sequence[str]) -> bool:
    """Segment-wise template match; ``{name:path}`` consumes the remainder."""
    template_segments = template.split("/")
    for index, seg in enumerate(template_segments):
        if seg.startswith("{") and seg.endswith(":path}"):
            return len(path_segments) > index
        if index >= len(path_segments):
            return False
        if seg.startswith("{") and seg.endswith("}"):
            if not path_segments[index]:
                return False
        elif seg != path_segments[index]:
            return False
    return len(path_segments) == len(template_segments)


def resolve_route_template(
    path: str,
    scope_route_path: str | None,
    templates: Sequence[str],
    template_set: frozenset[str],
) -> str:
    """Full route template for *path*, or the bounded ``unmatched`` fallback.

    ``scope["route"].path`` alone is not enough: for routes mounted through an
    included router it is relative (``/tasks/{task_id}`` without the
    ``/api/v1`` prefix), and it is absent entirely when a middleware
    short-circuits before routing (setup/CSRF guard rejections) or nothing
    matched (404s, SPA fallback). Known full templates therefore win first by
    segment match; any remaining router-reported path (e.g. runtime docs) is
    still a template, never a raw path.
    """
    if scope_route_path is not None and scope_route_path in template_set:
        return scope_route_path
    normalized = path.rstrip("/") or "/"
    path_segments = normalized.split("/")
    matches = [t for t in templates if _template_matches(t, path_segments)]
    if matches:
        # Most literal segments wins (specificity); template name breaks ties
        # deterministically.
        return min(matches, key=lambda t: (-_literal_segment_count(t), t))
    if scope_route_path is not None:
        return scope_route_path
    return UNMATCHED_ROUTE


def route_template(scope: Scope, templates: Sequence[str] = ()) -> str:
    """Route template for an ASGI ``scope`` against the known *templates*."""
    route = scope.get("route")
    route_path = getattr(route, "path", None)
    return resolve_route_template(
        str(scope.get("path") or ""),
        route_path if isinstance(route_path, str) and route_path else None,
        templates,
        frozenset(templates),
    )


def _record_safely(
    scope: Scope, middleware: MetricsMiddleware, status: int, started: float
) -> None:
    """Record one request, swallowing every metrics failure (fail-open)."""
    try:
        record_http_request(
            str(scope.get("method") or ""),
            middleware.template_for(scope),
            status,
            time.perf_counter() - started,
        )
    except Exception:  # noqa: BLE001 - metrics degrade, requests still serve
        logger.debug("http metrics recording failed", exc_info=True)


class MetricsMiddleware:
    """Raw ASGI RED recorder with bounded route-template labels.

    Raw ASGI (Gateway ``middleware/metrics.py`` pattern) rather than
    ``BaseHTTPMiddleware`` so streaming responses are untouched: latency is
    measured until the response *starts* (time to first byte), so a streamed
    body never skews the histogram for its whole duration. Non-HTTP scopes
    (websockets, lifespan) pass through unrecorded -- live sockets are
    represented by the ``dispatch_realtime_connections`` gauge instead of
    HTTP RED. Scrapes of ``/metrics`` itself are excluded so instrumentation
    never feeds on its own traffic.
    """

    def __init__(self, app: ASGIApp, *, templates: Sequence[str] = ()) -> None:
        self.app = app
        self.templates: tuple[str, ...] = tuple(templates)
        self._template_set: frozenset[str] = frozenset(self.templates)

    def template_for(self, scope: Scope) -> str:
        """Full route template for *scope* (see :func:`route_template`)."""
        route = scope.get("route")
        route_path = getattr(route, "path", None)
        return resolve_route_template(
            str(scope.get("path") or ""),
            route_path if isinstance(route_path, str) and route_path else None,
            self.templates,
            self._template_set,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        recorded = False

        async def send_wrapper(message: Message) -> None:
            nonlocal recorded
            if message["type"] == "http.response.start" and not recorded:
                recorded = True
                if scope.get("path") != METRICS_PATH:
                    _record_safely(scope, self, int(message["status"]), started)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            if not recorded and scope.get("path") != METRICS_PATH:
                _record_safely(scope, self, 500, started)
            raise

"""Prometheus metrics: HTTP RED, process collectors, one domain gauge.

Labels are bounded by construction: the ``route`` label is always a route
TEMPLATE (e.g. ``/api/v1/tasks/{task_id}``) resolved from the known template
set, never a raw path, id, or user input; unmatched requests collapse to the
single ``unmatched`` fallback. ``method`` is the HTTP verb and ``status`` the
numeric response code, both drawn from small finite sets.

The registry bootstrap, the RED counter/histogram pair, the fail-open
middleware loop and the text render come from ``quoin-metrics`` (ADR 0021).
Dispatch keeps the registry instance, the domain gauge, its full route-template
resolver, the ``/metrics`` endpoint and its auth policy.

The process/platform/GC collectors are attached explicitly to the custom
``REGISTRY`` served at ``/metrics`` rather than the prometheus_client default
registry, so a scrape never double-serves default-registry duplicates and
re-imports/app-factory reuse cannot register them twice. Dispatch is a single
app process by design (compose pins ``replicas: 1``; the realtime bus is
in-process), so the default in-process collectors are correct: multiprocess
mode (``PROMETHEUS_MULTIPROC_DIR``) is intentionally not configured or
supported, and each scrape reads the serving process's own statistics.

Instrumentation is fail-open: recording failures are swallowed (debug log)
so metrics can never break request handling. The one exception is the
``/metrics`` scrape itself: if rendering the registry fails, that scrape may
500, while normal requests still serve.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from datetime import datetime

from prometheus_client import CollectorRegistry, Gauge
from quoin_metrics import KNOWN_METHODS as KNOWN_METHODS
from quoin_metrics import (
    METRICS_PATH,
    UNMATCHED_ROUTE,
    HttpMetrics,
    render,
)
from quoin_metrics import OTHER_METHOD as OTHER_METHOD
from quoin_metrics import MetricsMiddleware as SharedMetricsMiddleware
from quoin_metrics import register_runtime_collectors as _register_runtime_collectors
from starlette.types import ASGIApp, Scope

from app.vocabularies import SCHEDULER_JOB_STATUSES

logger = logging.getLogger("dispatch.metrics")

# auto_describe is required for the platform and GC collectors: they only
# implement collect(), not describe(), so the registry discovers their series
# by collecting once at registration (and rejects duplicate names).
REGISTRY = CollectorRegistry(auto_describe=True)


def register_runtime_collectors(registry: CollectorRegistry = REGISTRY) -> None:
    """Attach process/platform/GC collectors to ``registry`` once.

    Thin default-registry adapter over ``quoin_metrics.register_runtime_collectors``:
    the shared implementation is idempotent per registry (lock plus weak set),
    so re-importing/reloading the module or reusing the app factory never
    registers duplicate collectors or timeseries.
    """
    _register_runtime_collectors(registry)


register_runtime_collectors()

HTTP_METRICS = HttpMetrics("dispatch", REGISTRY)
# Historical module attributes (the exact series objects the endpoint serves).
HTTP_REQUESTS_TOTAL = HTTP_METRICS.requests
HTTP_REQUEST_DURATION_SECONDS = HTTP_METRICS.duration

# The one domain gauge: live realtime connections in this process. Read
# synchronously from WsManager.connection_count at scrape time (an O(1) set
# length) -- genuinely live state with no polling thread and no labels.
REALTIME_CONNECTIONS = Gauge(
    "dispatch_realtime_connections",
    "Live realtime WebSocket connections in this process",
    registry=REGISTRY,
)

# Scheduler domain gauges: bounded status label set, refreshed once per tick.
SCHEDULER_JOBS = Gauge(
    "dispatch_scheduler_jobs",
    "Scheduler jobs by status",
    labelnames=("status",),
    registry=REGISTRY,
)
SCHEDULER_LAST_TICK = Gauge(
    "dispatch_scheduler_last_tick_timestamp_seconds",
    "Unix time of the last completed scheduler tick (0 before the first)",
    registry=REGISTRY,
)
SCHEDULER_LEADER = Gauge(
    "dispatch_scheduler_leader",
    "1 when this process holds the scheduler advisory lock",
    registry=REGISTRY,
)


def record_http_request(method: str, route: str, status: int, duration: float) -> None:
    """Record one RED observation through the shared pair (fail-open)."""
    HTTP_METRICS.record(method, route, status, duration)


def refresh_realtime_connections(connection_count: int) -> None:
    """Publish the live realtime connection count. Fail-open: never raises."""
    try:
        REALTIME_CONNECTIONS.set(max(0, connection_count))
    except Exception:  # noqa: BLE001 - metrics degrade, scrapes still serve
        logger.debug("realtime gauge refresh failed", exc_info=True)


def refresh_scheduler_metrics(
    *,
    counts: dict[str, int],
    last_tick: datetime | None,
    leader: bool,
) -> None:
    """Publish scheduler gauges. Fail-open: never raises."""
    try:
        for status in SCHEDULER_JOB_STATUSES:
            SCHEDULER_JOBS.labels(status=status).set(max(0, int(counts.get(status, 0))))
        SCHEDULER_LAST_TICK.set(last_tick.timestamp() if last_tick is not None else 0.0)
        SCHEDULER_LEADER.set(1 if leader else 0)
    except Exception:  # noqa: BLE001 - metrics degrade, scheduling continues
        logger.debug("scheduler gauge refresh failed", exc_info=True)


def render_metrics() -> tuple[bytes, str]:
    """Render the registry in Prometheus text format with its content type.

    Unlike recording, a failure here propagates: a broken ``/metrics``
    scrape itself may 500 (normal request handling is unaffected).
    """
    return render(REGISTRY)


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


class MetricsMiddleware(SharedMetricsMiddleware):
    """Raw ASGI RED recorder with Dispatch's full route-template labels.

    The shared middleware owns skip-prefix handling, time-to-first-byte
    timing, exception-to-500 recording and fail-open semantics. Dispatch
    supplies only its template resolver: included-router
    ``scope["route"].path`` values are relative, so the known full template
    set wins by segment match. Non-HTTP scopes pass through unrecorded --
    live sockets are represented by the ``dispatch_realtime_connections``
    gauge instead of HTTP RED.
    """

    def __init__(self, app: ASGIApp, *, templates: Sequence[str] = ()) -> None:
        super().__init__(app, HTTP_METRICS, skip_prefixes=(METRICS_PATH,))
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

    def _record_safely(self, scope: Scope, status: int, started: float) -> None:
        """Record with the host resolver, swallowing metrics failures.

        quoin-metrics 0.1.1 exposes no public resolver hook; this single
        overridden seam keeps Dispatch's route labels while the shared
        ``__call__`` keeps the timing/skip/exception contract.
        """
        try:
            record_http_request(
                str(scope.get("method") or ""),
                self.template_for(scope),
                status,
                time.perf_counter() - started,
            )
        except Exception:  # noqa: BLE001 - metrics degrade, requests still serve
            logger.debug("http metrics recording failed", exc_info=True)

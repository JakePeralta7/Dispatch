"""FastAPI application factory: logging, request ids, health, error shape."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request, Response
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import __version__
from app.api.oidc import router as oidc_router
from app.api.router import api_router
from app.auth.csrf import new_csrf_secret
from app.auth.middleware import prime_setup_cache, register_guards
from app.auth.setup import run_startup_setup_hook
from app.auth.throttle import LoginThrottle
from app.config import Settings
from app.db import create_engine_from_settings, create_session_factory, init_db
from app.errors import ERROR_RESPONSES, http_error_handler, register_exception_handlers
from app.events import build_event_bus
from app.logging_config import configure_logging, request_id_var
from app.metrics import (
    MetricsMiddleware,
    refresh_realtime_connections,
    register_runtime_collectors,
    render_metrics,
)
from app.realtime.manager import WsManager, resolve_session_factory
from app.realtime.router import router as realtime_router
from app.realtime.tickets import TicketStore
from app.request_id import normalize_request_id
from app.retention import start_retention_task
from app.scheduler import SchedulerState, start_scheduler_task
from app.services.automation_engine import AutomationEventCollector
from app.services.forms import FormSubmissionThrottle
from app.services.security_audit import bind_audit_request, reset_audit_request
from app.services.settings import startup_load_settings
from app.services.sharing import ShareAccessThrottle
from app.services.webhooks import WebhookOutbox
from app.storage import build_storage_backend
from app.webhook_delivery import start_dispatcher

logger = logging.getLogger("dispatch.api")

API_PREFIX = "/api/v1"

# First path segments that name a machine probe, never a browser page.
# The canonical ``/healthz``/``/readyz`` are real routes (registered in
# ``create_app`` ahead of the SPA fallback); this set is defence in depth
# so any other probe-shaped miss (``/health``, ``/livez``, ...) is a JSON
# 404 instead of false-healthy SPA HTML (gateway pattern, Task 3).
_PROBE_FIRST_SEGMENTS = frozenset({"health", "healthz", "ready", "readyz", "livez", "healthcheck"})

_READY_TIMEOUT_SECONDS = 2.0

# Process-static cache for the known full route templates used by the
# metrics middleware (see _route_templates).
_ROUTE_TEMPLATES_CACHE: tuple[str, ...] | None = None

# Logging (JSON formatter, request-id context/filter, redaction and handler
# installation) delegates to shared quoin-web through app/logging_config.py;
# request-id validation/generation delegates through app/request_id.py.
# configure_logging() is idempotent and never clears root handlers, so
# pytest's caplog handler survives app re-creation (every test builds a fresh
# app). ``request_id_var`` is imported above and bound per request below.


# The built frontend, served by the backend when present (Task 8). Derived
# from this file's location so the working directory never matters; tests
# pass an explicit directory instead.
DEFAULT_WEB_DIST_DIR = Path(__file__).resolve().parents[1] / "web" / "dist"


def _register_spa_serving(app: FastAPI, dist_dir: Path) -> None:
    """Serve the built SPA from the 404 handler, registered last.

    Matching runs before this handler, so real routes always win (a
    catch-all route would shadow routes registered after the app factory
    runs). Unmatched non-API GETs serve the matching file under *dist_dir*
    when one exists, else ``index.html`` so client routes deep-link.
    Everything else delegates to the standard JSON error handler: unknown
    ``/api`` paths and probe-shaped paths (see ``_PROBE_FIRST_SEGMENTS``)
    stay JSON 404s and the machine surface never returns HTML. The
    fail-closed middleware already passes non-API paths, and the
    ``/api/v1`` gate is untouched.
    """
    index = dist_dir / "index.html"
    if not index.is_file():
        return
    resolved_dist = dist_dir.resolve()

    @app.exception_handler(StarletteHTTPException)
    async def spa_or_http_error(request: Request, exc: StarletteHTTPException) -> Response:
        path = request.url.path
        first_segment = path.lstrip("/").split("/", 1)[0]
        if (
            exc.status_code == 404
            and request.method in {"GET", "HEAD"}
            and path != "/api"
            and not path.startswith("/api/")
            and first_segment not in _PROBE_FIRST_SEGMENTS
        ):
            relative = path.lstrip("/")
            candidate = (resolved_dist / relative).resolve() if relative else resolved_dist
            if relative and resolved_dist in candidate.parents and candidate.is_file():
                headers = (
                    {"Cache-Control": "public, max-age=31536000, immutable"}
                    if relative.startswith("assets/")
                    else None
                )
                return FileResponse(candidate, headers=headers)
            # Fall back to the SPA only for extensionless paths. A missing
            # path WITH a suffix (a stale hashed asset such as
            # /assets/old-hash.js) is a real 404: serving index HTML there
            # blanks the app with an HTML-as-JS MIME error instead.
            final_segment = path.rsplit("/", 1)[-1]
            if "." in final_segment:
                return await http_error_handler(request, exc)
            # no-cache: a stale cached index can reference hashed assets
            # that no longer exist after an upgrade.
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return await http_error_handler(request, exc)


def _register_runtime_docs(app: FastAPI) -> None:
    """Register /docs, /redoc and /openapi.json when stored settings enable them.

    Runtime docs are a startup-applied setting (restart_required): the
    FastAPI constructor only knows the bootstrap/env flags (docs off by
    default). After the lifespan loads the database overlay, enabling them
    adds the same default docs responses without touching the OpenAPI
    schema (all three routes are schema-excluded).
    """
    if app.openapi_url is not None:
        return

    @app.get("/openapi.json", include_in_schema=False)
    async def runtime_openapi() -> JSONResponse:
        return JSONResponse(app.openapi())

    @app.get("/docs", include_in_schema=False)
    async def runtime_swagger_ui() -> Response:
        return get_swagger_ui_html(openapi_url="/openapi.json", title=f"{app.title} - Swagger UI")

    @app.get("/redoc", include_in_schema=False)
    async def runtime_redoc() -> Response:
        return get_redoc_html(openapi_url="/openapi.json", title=f"{app.title} - ReDoc")

    app.docs_url = "/docs"
    app.redoc_url = "/redoc"
    app.openapi_url = "/openapi.json"


class ReadinessChecks(BaseModel):
    """Per-dependency readiness state (closed literals, no detail leaks)."""

    database: Literal["ok", "unavailable", "not_configured"] = "unavailable"


class ReadinessOut(BaseModel):
    """Typed readiness body: ready only when every check the app needs to
    serve traffic passes. Distinct from liveness (`/healthz`), which
    deliberately has no dependency checks so a database outage cannot
    make a running process look dead to the supervisor."""

    status: Literal["ready", "not_ready"]
    checks: ReadinessChecks
    version: str = __version__


async def _check_database(engine: AsyncEngine | None) -> bool:
    """Probe the database the app serves from. Never raises."""
    if engine is None:
        return False
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 - readiness reports, it never raises
        # ``asyncio.CancelledError`` is a ``BaseException`` on py3.14, so
        # this handler deliberately does not swallow cancellation or the
        # ``wait_for`` timeout that cancels this probe; those propagate to
        # the readiness handler's own ``except Exception`` (timeout) or to
        # the caller (cancellation). Only genuine probe failures log here.
        logger.warning("readiness: database check failed", exc_info=True)
        return False
    return True


def _route_templates(app: FastAPI) -> tuple[str, ...]:
    """All full route templates of *app*, computed once per process.

    Included-router ``route.path`` values are relative to their sub-router
    (``/tasks/{task_id}``), so the canonical full templates come from the
    OpenAPI path table (``/api/v1/tasks/{task_id}``), unioned with the
    top-level route paths (root probes, ``/metrics``, runtime docs) that
    the schema excludes. The routing table is process-static -- it does
    not depend on settings -- so caching it cannot go stale within a
    process, and deriving it from the assembled app cannot drift when
    routers are added.
    """
    global _ROUTE_TEMPLATES_CACHE
    if _ROUTE_TEMPLATES_CACHE is None:
        templates = {path for route in app.routes if (path := getattr(route, "path", None))}
        templates.update(app.openapi()["paths"])
        _ROUTE_TEMPLATES_CACHE = tuple(sorted(templates))
    return _ROUTE_TEMPLATES_CACHE


def create_app(settings: Settings | None = None, *, web_dist_dir: Path | None = None) -> FastAPI:
    """Build the Dispatch app. `settings` defaults to a fresh `Settings()`.

    `web_dist_dir` overrides the SPA directory served by the catch-all
    fallback (default: ``web/dist`` beside this package, when built).
    """
    resolved = settings if settings is not None else Settings()
    configure_logging(resolved.log_level)
    # Idempotent per registry: module import already registered the runtime
    # collectors once; re-calling here keeps repeated create_app() calls
    # (every test) from ever double-registering collector series.
    register_runtime_collectors()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Migrations run first, on a dedicated migration-role engine built
        # from the same settings but with statement_timeout disabled (0):
        # DDL and the T58 advisory-lock wait can legitimately exceed the web
        # query timeout, and the lock stays pinned on that engine's dedicated
        # connection exactly as before. It is disposed before the web engine
        # serves, so the two pools never overlap in the connection budget.
        migration_engine = create_engine_from_settings(resolved, statement_timeout_ms=0)
        try:
            await init_db(resolved.database_url, engine=migration_engine)
        finally:
            await migration_engine.dispose()
        # The web engine lives for the process, built from the explicit
        # settings (never the settings singleton).
        engine = create_engine_from_settings(resolved)
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        # Runtime settings live in Postgres: run the one-time legacy env
        # import, then build the effective snapshot (bootstrap env + DB
        # overlay + decrypted secrets). Startup-only fields take effect here.
        effective = await startup_load_settings(app.state.session_factory, resolved)
        app.state.settings = effective
        configure_logging(effective.log_level)
        if effective.enable_docs:
            _register_runtime_docs(app)
        await run_startup_setup_hook(app.state.session_factory)
        # Prime the fail-closed setup gate's cache so the first request never
        # pays the completion query; the bootstrap handler flips it later.
        await prime_setup_cache(app)
        # Finite-retention loop (DP8): an in-process lifespan task, like
        # the realtime sender tasks -- Dispatch has no cron/worker and
        # compose pins one replica. Disabled settings start nothing.
        retention_task = start_retention_task(app.state.session_factory, effective)
        app.state.retention_task = retention_task
        # The scheduler is the first long-running background component: it
        # leads through a Postgres advisory lock, exposes state for the admin
        # status endpoint and shuts down gracefully on lifespan cancellation.
        scheduler_state = SchedulerState()
        scheduler_task = start_scheduler_task(
            engine,
            app.state.session_factory,
            effective,
            scheduler_state,
            event_bus=app.state.event_bus,
        )
        app.state.scheduler_state = scheduler_state
        app.state.scheduler_task = scheduler_task
        # Outbound-webhook dispatcher: same in-process lifespan pattern,
        # serialised across replicas by a Postgres advisory lock per tick.
        webhook_task = start_dispatcher(app.state.session_factory, effective)
        app.state.webhook_task = webhook_task
        try:
            yield
        finally:
            if scheduler_task is not None:
                scheduler_task.cancel()
                try:
                    await scheduler_task
                except asyncio.CancelledError:
                    pass
                except Exception:  # noqa: BLE001 - shutdown must still dispose the engine
                    logger.exception("scheduler task failed during shutdown")
            for task in (retention_task, webhook_task):
                if task is None:
                    continue
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            await engine.dispose()

    # The schema is exported at build time for the UI's types
    # (`python -m app export-openapi` -> contracts/openapi-v1.json); runtime docs
    # are served only when explicitly enabled (DISPATCH_ENABLE_DOCS=true).
    docs_enabled = resolved.enable_docs
    app = FastAPI(
        title="Dispatch",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.settings = resolved
    # Bootstrap env-only base settings, kept so PUT/startup reloads can
    # rebuild the effective snapshot without confusing it with the overlay.
    app.state.bootstrap_settings = resolved
    # Fresh bus per app instance, owned by this app only: request sessions
    # are bound to it by app.db.get_session, so the task engine's post-commit
    # hook publishes through the serving app's bus -- never a process-global
    # one swapped here. HTTP-test transports (which never run lifespan) are
    # wired to this app's WebSocket manager all the same, and two app
    # instances in one process cannot cross-publish.
    event_bus = build_event_bus(resolved.event_bus)
    app.state.event_bus = event_bus
    app.state.ticket_store = TicketStore()
    ws_manager = WsManager(session_factory_resolver=lambda: resolve_session_factory(app))
    event_bus.subscribe(ws_manager.publish)
    # Durable webhook outbox: the same committed activity events that drive
    # the sockets are fanned out into `webhook_delivery` rows after commit.
    # With outbound webhooks disabled, nothing is enqueued either -- the flag
    # turns the feature off, not just its dispatcher (subscriptions stay
    # manageable, and rows queue again after a restart with it enabled).
    if resolved.webhooks_enabled:
        event_bus.subscribe(WebhookOutbox(lambda: getattr(app.state, "session_factory", None)))
    # Automation collector: the same committed activity events match rules and
    # enqueue durable runs. It opens its own session per event (the publisher
    # has already committed) and never raises into the publisher.
    event_bus.subscribe(
        AutomationEventCollector(lambda: getattr(app.state, "session_factory", None))
    )
    app.state.ws_manager = ws_manager
    app.state.storage = build_storage_backend(resolved.storage_backend, resolved.attachment_dir)
    app.state.csrf_secret = new_csrf_secret()
    app.state.login_throttle = LoginThrottle()
    # Public form intake throttle: in-process like the login throttle, bounded
    # and single-replica by the same deployment contract.
    app.state.form_submission_throttle = FormSubmissionThrottle()
    # Public share-link throttles: reads (60/min) and password attempts
    # (10/5 min) are separate bounded instances so neither consumes nor
    # resets the other's budget.
    app.state.share_access_throttle = ShareAccessThrottle()
    app.state.share_password_throttle = ShareAccessThrottle(limit=10, window_seconds=300.0)

    register_guards(app)

    register_exception_handlers(app)

    @app.middleware("http")
    async def request_id_and_logging(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = normalize_request_id(request.headers.get("X-Request-ID"))
        # Stamped on the request so error handlers (including the outer 500
        # handler, where the context var has already been reset) can echo the
        # same id into the problem+json body.
        request.state.request_id = request_id
        token = request_id_var.set(request_id)
        # Security audit writers deep in the service layer read this to
        # record IP/user-agent/request id without a Request parameter.
        audit_token = bind_audit_request(request)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            # Log before the finally-block reset, while the context var
            # still carries this request's id for the log filter.
            logger.info(
                "%s %s -> %s (%sms)",
                request.method,
                request.url.path,
                response.status_code,
                round((time.perf_counter() - started) * 1000, 1),
            )
            return response
        finally:
            reset_audit_request(audit_token)
            request_id_var.reset(token)

    # The canonical probe paths are the ``/api/v1`` pair; the root
    # ``/healthz``/``/readyz`` aliases delegate to the same handlers so a
    # checker pointed at the conventional root paths gets the real JSON
    # bodies, never SPA HTML from the fallback below. Root aliases are
    # excluded from the OpenAPI schema (the canonical pair is documented
    # there) and pass the setup gate untouched: the gate only applies to
    # ``/api/v1`` paths, while the canonical pair stay allowlisted there.
    @app.get(f"{API_PREFIX}/healthz")
    @app.get("/healthz", include_in_schema=False)
    def healthz(response: Response) -> dict[str, str]:
        # Liveness only: deliberately no database dependency, so a database
        # outage cannot make a running process look dead to the supervisor.
        # ``Response`` injection sets the header without touching the
        # documented schema (gateway pattern, Task 3).
        response.headers["Cache-Control"] = "no-store"
        return {"status": "ok", "version": __version__}

    @app.get(
        f"{API_PREFIX}/readyz",
        response_model=ReadinessOut,
        responses={
            503: {
                "model": ReadinessOut,
                "description": "A dependency the app needs to serve traffic is unavailable.",
            }
        },
    )
    @app.get(
        "/readyz",
        response_model=ReadinessOut,
        responses={
            503: {
                "model": ReadinessOut,
                "description": "A dependency the app needs to serve traffic is unavailable.",
            }
        },
        include_in_schema=False,
    )
    async def readyz(request: Request) -> JSONResponse:
        # Readiness, unlike liveness: the process must reach the database
        # it serves from. No engine on app.state (lifespan not run) reads
        # as ``not_configured`` rather than raising; a failed or timed-out
        # probe reads as ``unavailable``. Either way the handler reports
        # 503 with the typed body and never raises (a timeout surfaces as
        # ``TimeoutError`` from ``wait_for``; cancellation is a
        # ``BaseException`` on py3.14 and correctly propagates).
        engine = getattr(app.state, "engine", None)
        try:
            database_ok = await asyncio.wait_for(
                _check_database(engine), timeout=_READY_TIMEOUT_SECONDS
            )
        except Exception:  # noqa: BLE001 - readiness reports, it never raises
            database_ok = False
        if database_ok:
            database_state: Literal["ok", "unavailable", "not_configured"] = "ok"
        elif engine is None:
            database_state = "not_configured"
        else:
            database_state = "unavailable"
        payload = ReadinessOut(
            status="ready" if database_ok else "not_ready",
            checks=ReadinessChecks(database=database_state),
        )
        return JSONResponse(
            status_code=200 if database_ok else 503,
            content=payload.model_dump(),
            headers={"Cache-Control": "no-store"},
        )

    # Unauthenticated by design: Prometheus scrapers do not authenticate.
    # The root path keeps pre-setup scrapes working -- the fail-closed and
    # CSRF guards only apply under ``/api/v1`` (non-API paths pass), while
    # an ``/api/v1`` placement would be setup-gated. Schema-excluded like
    # the root probe aliases, so the exported OpenAPI spec is unchanged.
    # Restrict this endpoint at the reverse proxy in real deployments
    # (see docs/operations.md#metrics).
    @app.get("/metrics", include_in_schema=False)
    def metrics_endpoint(request: Request) -> Response:
        # Refresh the one domain gauge from live in-memory state (an O(1)
        # set length); a refresh failure degrades to the last published
        # value and must never break the scrape.
        try:
            ws_manager = getattr(app.state, "ws_manager", None)
            refresh_realtime_connections(int(getattr(ws_manager, "connection_count", 0) or 0))
        except Exception:  # noqa: BLE001 - metrics degrade, scrape still serves
            logger.debug("realtime gauge refresh failed", exc_info=True)
        # Rendering itself may raise: a broken scrape may 500, but normal
        # request handling is unaffected (see app/metrics.py).
        body, content_type = render_metrics()
        return Response(content=body, media_type=content_type)

    # Every API operation documents the shared error envelope (422 plus a
    # default response), so generated clients know the problem+json shape.
    app.include_router(api_router, prefix=API_PREFIX, responses=ERROR_RESPONSES)
    app.include_router(realtime_router, prefix=API_PREFIX, responses=ERROR_RESPONSES)
    # Canonical OIDC RP aliases (no /v1). The v1 routes remain the
    # documented compat surface via api_router; these are schema-hidden.
    app.include_router(oidc_router, prefix="/api", include_in_schema=False)

    # RED instrumentation added LAST so it is the outermost middleware: it
    # observes every response, including setup/CSRF guard short-circuits
    # that never reach routing (template resolution falls back to the
    # known-template match for those -- see app/metrics.py).
    app.add_middleware(MetricsMiddleware, templates=_route_templates(app))

    _register_spa_serving(app, web_dist_dir or DEFAULT_WEB_DIST_DIR)

    return app


app = create_app()

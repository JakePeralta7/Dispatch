"""FastAPI application factory: logging, request ids, health, error shape."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar

from fastapi import FastAPI, Request, Response

from app import __version__
from app.api.router import api_router
from app.auth.csrf import new_csrf_secret
from app.auth.middleware import register_guards
from app.auth.setup import run_startup_setup_hook
from app.auth.throttle import LoginThrottle
from app.config import Settings
from app.db import create_engine, create_session_factory, init_db
from app.errors import register_exception_handlers
from app.events import InProcessEventBus, set_event_bus
from app.realtime.manager import WsManager, resolve_session_factory
from app.realtime.router import router as realtime_router
from app.realtime.tickets import TicketStore

logger = logging.getLogger("dispatch.api")

API_PREFIX = "/api/v1"

# The current request's id, bound for the duration of one request so log
# records emitted while handling it can carry the same value.
request_id_var: ContextVar[str] = ContextVar("dispatch_request_id", default="-")


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


# The single handler this module has installed, if any. Re-creating the app
# (every test does) must never clear root handlers again: doing so removed
# pytest's caplog handler and silently swallowed log records in tests.
_installed_logging_handler: logging.Handler | None = None


def _configure_logging(level: str) -> None:
    global _installed_logging_handler
    root = logging.getLogger()
    if _installed_logging_handler is not None and _installed_logging_handler in root.handlers:
        root.setLevel(level.upper())
        return
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s request_id=%(request_id)s %(message)s"
        )
    )
    handler.addFilter(_RequestIdFilter())
    root.addHandler(handler)
    _installed_logging_handler = handler
    root.setLevel(level.upper())


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the Dispatch app. `settings` defaults to a fresh `Settings()`."""
    resolved = settings if settings is not None else Settings()
    _configure_logging(resolved.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # The engine lives for the process, built from the explicit URL (never
        # the settings singleton); init_db migrates the Postgres database.
        engine = create_engine(resolved.database_url)
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        await init_db(resolved.database_url, engine=engine)
        await run_startup_setup_hook(app.state.session_factory)
        try:
            yield
        finally:
            await engine.dispose()

    app = FastAPI(title="Dispatch", version=__version__, lifespan=lifespan)
    app.state.settings = resolved
    # Fresh bus per app instance, installed as the process-global
    # get_event_bus() that the task engine publishes through after commit.
    # Swapping the global here (instead of only subscribing in lifespan)
    # keeps HTTP-test transports -- which never run lifespan -- wired to
    # this app's WebSocket manager. Sequential create_app() calls (every
    # test) make the swap safe: the previous app's bus and manager are
    # simply abandoned with it, so no subscriber can leak across apps.
    event_bus = InProcessEventBus()
    set_event_bus(event_bus)
    app.state.event_bus = event_bus
    app.state.ticket_store = TicketStore()
    ws_manager = WsManager(session_factory_resolver=lambda: resolve_session_factory(app))
    event_bus.subscribe(ws_manager.publish)
    app.state.ws_manager = ws_manager
    app.state.csrf_secret = new_csrf_secret()
    app.state.login_throttle = LoginThrottle()

    register_guards(app)

    register_exception_handlers(app)

    @app.middleware("http")
    async def request_id_and_logging(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        token = request_id_var.set(request_id)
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
            request_id_var.reset(token)

    @app.get(f"{API_PREFIX}/healthz")
    def healthz() -> dict[str, str]:
        # Liveness only: deliberately no database dependency, so a database
        # outage cannot make a running process look dead to the supervisor.
        return {"status": "ok", "version": __version__}

    app.include_router(api_router, prefix=API_PREFIX)
    app.include_router(realtime_router, prefix=API_PREFIX)

    return app


app = create_app()

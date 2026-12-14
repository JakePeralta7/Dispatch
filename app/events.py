"""Event bus for realtime activity fan-out.

Task 5 records activity and publishes it after the transaction commits; Task 7
subscribes WebSocket connections. The protocol is async so a future
out-of-process bus (e.g. Postgres LISTEN/NOTIFY) can replace the in-process one
without changing callers. Single-replica deployment is pinned in compose.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

logger = logging.getLogger("dispatch.events")


@dataclass(frozen=True, slots=True)
class ActivityEvent:
    """Payload published for one committed ``activity_event`` row.

    ``activity_id`` is the monotonic row id clients use as the resync cursor.
    Build with keywords: ``ActivityEvent(activity_id=..., verb=..., task_id=...)``.
    """

    activity_id: int
    verb: str
    workspace_id: int | None = None
    project_id: int | None = None
    task_id: int | None = None
    changes: dict[str, Any] | None = None


#: A subscriber may be sync or async; the bus awaits awaitable results.
Subscriber = Callable[[ActivityEvent], Awaitable[None] | None]


class EventBus(Protocol):
    """Minimal publish/subscribe seam for activity events."""

    def subscribe(self, subscriber: Subscriber) -> None: ...

    def unsubscribe(self, subscriber: Subscriber) -> None: ...

    async def publish_activity(self, event: ActivityEvent) -> None: ...


class InProcessEventBus:
    """Fan-out to in-process subscribers.

    A subscriber that raises is logged and skipped: publishing happens after
    the caller's transaction committed, so a broken WebSocket must not turn a
    successful write into a 500 response.
    """

    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []

    def subscribe(self, subscriber: Subscriber) -> None:
        if subscriber not in self._subscribers:
            self._subscribers.append(subscriber)

    def unsubscribe(self, subscriber: Subscriber) -> None:
        if subscriber in self._subscribers:
            self._subscribers.remove(subscriber)

    async def publish_activity(self, event: ActivityEvent) -> None:
        for subscriber in list(self._subscribers):
            try:
                result = subscriber(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:  # noqa: BLE001 - isolate one bad subscriber
                logger.exception("activity subscriber %r failed", subscriber)


#: Name -> bus class, selected by ``Settings.event_bus``. The in-process
#: bus is today's only implementation and the default (single-replica
#: deployment is pinned in compose).
EVENT_BUSES: dict[str, type[InProcessEventBus]] = {"inprocess": InProcessEventBus}


def build_event_bus(name: str) -> EventBus:
    """Instantiate the event bus named *name*.

    An unknown name fails naming the valid keys, so a typo in deployment
    config is a startup error, never a silent fallback to in-process.
    """
    cls = EVENT_BUSES.get(name)
    if cls is None:
        valid = ", ".join(sorted(EVENT_BUSES))
        raise ValueError(f"Unknown event bus {name!r}; valid event buses: {valid}")
    return cls()


_event_bus: EventBus | None = None


def get_event_bus() -> EventBus:
    """Return the process-wide bus, creating the in-process one on first use."""
    global _event_bus
    if _event_bus is None:
        _event_bus = InProcessEventBus()
    return _event_bus


def set_event_bus(bus: EventBus) -> None:
    """Install *bus* (tests swap in isolated instances; the app factory exposes it)."""
    global _event_bus
    _event_bus = bus

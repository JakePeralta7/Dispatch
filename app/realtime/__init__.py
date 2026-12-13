"""Realtime WebSocket support: single-use tickets, fan-out manager, routes.

The bus is in-process only (single-replica v1, pinned in compose.yaml): a
Postgres LISTEN/NOTIFY bus would slot in behind the same
app.events.EventBus protocol without touching callers.
"""

from __future__ import annotations

from app.realtime.manager import Connection, WsManager
from app.realtime.tickets import TicketStore

__all__ = ["Connection", "TicketStore", "WsManager"]

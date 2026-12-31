"""Secret redaction for error details, messages and telemetry payloads."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, cast

from pydantic import SecretStr
from quoin_client.plugins.builtin.redaction import REDACTED
from quoin_client.plugins.builtin.redaction import RedactionPlugin as _QuoinRedactionPlugin

from ..base import ErrorContext, Plugin, PluginSlot

__all__ = ["REDACTED", "RedactionPlugin"]


class RedactionPlugin(Plugin):
    """Scrub secrets from the strings plugins attach to a failure."""

    id = "redaction"
    slot = PluginSlot.OBSERVABILITY

    def __init__(self, secrets: Iterable[str | SecretStr] = ()) -> None:
        self._impl = _QuoinRedactionPlugin(secrets)

    def redact(self, text: str) -> str:
        """Return ``text`` with configured secrets and token-like values removed."""
        return self._impl.redact(text)

    def on_error(self, ctx: ErrorContext) -> None:
        self._impl.on_error(cast(Any, ctx))

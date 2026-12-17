"""Secret redaction for error details and telemetry payloads.

Configured secret values are removed verbatim (longest first), then
authorization headers, cookies and token-like ``key=value`` pairs are replaced
with ``[REDACTED]``. The plugin never touches the original error object: it
attaches redacted copies as details, because an :class:`ErrorContext` cannot
turn a failure into a success or replace the typed error.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from pydantic import SecretStr

from ..base import ErrorContext, Plugin, PluginSlot

__all__ = ["REDACTED", "RedactionPlugin"]

REDACTED = "[REDACTED]"

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?i)\b(proxy-authorization|authorization)\s*[:=]\s*[^\r\n]+"),
        rf"\1: {REDACTED}",
    ),
    (
        re.compile(r"(?i)\b(set-cookie|cookie)\s*[:=]\s*[^\r\n]+"),
        rf"\1: {REDACTED}",
    ),
    (
        re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]+=*"),
        f"Bearer {REDACTED}",
    ),
    (
        re.compile(
            r"(?i)\b(access[_-]?token|api[_-]?key|password|passwd|refresh[_-]?token|secret|token)"
            r"\s*[:=]\s*[^\s,;&]+"
        ),
        rf"\1={REDACTED}",
    ),
    (
        re.compile(r"\b(?:gh[pousr]|glpat|xox[abprs]|sk|pk)_[A-Za-z0-9_\-]{16,}\b"),
        REDACTED,
    ),
)


class RedactionPlugin(Plugin):
    """Scrub secrets from the strings plugins attach to a failure."""

    id = "redaction"
    slot = PluginSlot.OBSERVABILITY

    def __init__(self, secrets: Iterable[str | SecretStr] = ()) -> None:
        values: set[str] = set()
        for secret in secrets:
            raw = secret.get_secret_value() if isinstance(secret, SecretStr) else str(secret)
            if raw:
                values.add(raw)
        self._secrets = tuple(sorted(values, key=len, reverse=True))

    def redact(self, text: str) -> str:
        """Return ``text`` with configured secrets and token-like values removed."""
        result = text
        for secret in self._secrets:
            result = result.replace(secret, REDACTED)
        for pattern, replacement in _PATTERNS:
            result = pattern.sub(replacement, result)
        return result

    def on_error(self, ctx: ErrorContext) -> None:
        for name, value in ctx.details.items():
            ctx.add_detail(name, self.redact(value))
        message = getattr(ctx.error, "message", None)
        ctx.add_detail(
            "error_message",
            self.redact(str(message if message is not None else ctx.error)),
        )

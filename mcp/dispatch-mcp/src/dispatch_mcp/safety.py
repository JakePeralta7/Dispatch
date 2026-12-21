"""Dry-run plans and opaque plan tokens for destructive tools.

A destructive tool can be called with `dry_run=true` to preview what it would
affect: the target's IDs, keys and names plus a count, never a write. The
preview carries a short-lived `plan_token` derived from the tool name, its
arguments and the observed target state. Passing that token back with
`confirm=true` lets the apply detect that the target changed (or that the
token belongs to another call) and fail with `CONFLICT` before deleting
anything.

The token is an HMAC over a per-process random secret, so it is stateless
(no server-side store), unforgeable by the model, and invalid after a restart.
It proves *state continuity*, not human approval: a model that can call the
dry run can also echo the token. The real human approval is the MCP client's
tool-approval UI; `confirm=true` is a second gate, never the only one.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from dispatch_mcp import runtime, trust
from dispatch_mcp.results import DeletedResult, PlanResult

PLAN_TOKEN_TTL_SECONDS = 600

_SECRET = secrets.token_bytes(32)


def canonical(value: Any) -> str:
    """Deterministic JSON used for token binding and conflict messages."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)


def _expiry(now: float | None = None) -> int:
    return int(time.time() if now is None else now) + PLAN_TOKEN_TTL_SECONDS


def _digest(tool: str, arguments: dict[str, Any], target: dict[str, Any], expires: int) -> str:
    message = "\n".join((tool, str(expires), canonical(arguments), canonical(target)))
    return hmac.new(_SECRET, message.encode("utf-8"), hashlib.sha256).hexdigest()


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat()


@dataclass(frozen=True, slots=True)
class Plan:
    """What one destructive call would affect, bound to the observed state."""

    tool: str
    action: str
    arguments: dict[str, Any]
    target: dict[str, Any]
    affected_count: int = 1
    note: str | None = None

    def token(self, *, now: float | None = None) -> tuple[str, str]:
        """Return `(plan_token, expires_at)` for this plan."""
        expires = _expiry(now)
        digest = _digest(self.tool, self.arguments, self.target, expires)
        return f"{expires}.{digest}", _iso(expires)

    def preview(self, *, now: float | None = None) -> DeletedResult:
        """Build the DeletedResult-shaped dry-run response."""
        token, expires_at = self.token(now=now)
        plan: PlanResult = {
            "tool": self.tool,
            "action": self.action,
            "affected_count": self.affected_count,
            "target": self.target,
            "plan_token": token,
            "plan_token_expires_at": expires_at,
        }
        if self.note:
            plan["note"] = self.note
        return {"deleted": False, "status": 0, "dry_run": True, "plan": plan}

    def verify(self, token: str, *, now: float | None = None) -> None:
        """Fail unless `token` was issued for this exact plan and state.

        Raises `INVALID_INPUT` for a malformed or expired token and
        `CONFLICT` (with the current state in the message) when the target
        changed since the dry run.
        """
        expires_raw, separator, digest = token.partition(".")
        if not separator or not expires_raw.isdigit() or not digest or not digest.isascii():
            raise runtime.DispatchMcpError(
                "INVALID_INPUT",
                f"{self.tool}: plan_token is malformed; re-run with dry_run=true",
            )
        expires = int(expires_raw)
        current = int(time.time() if now is None else now)
        if expires < current:
            raise runtime.DispatchMcpError(
                "INVALID_INPUT",
                f"{self.tool}: plan_token expired at {_iso(expires)}; re-run with dry_run=true",
            )
        expected = _digest(self.tool, self.arguments, self.target, expires)
        if not hmac.compare_digest(expected, digest):
            raise runtime.DispatchMcpError(
                "CONFLICT",
                f"{self.tool}: the target changed since the dry run (or the token belongs to "
                "other arguments); re-run with dry_run=true. Current state: "
                f"{trust.fence_text(canonical(self.target))}",
            )


__all__ = ["PLAN_TOKEN_TTL_SECONDS", "Plan", "canonical"]

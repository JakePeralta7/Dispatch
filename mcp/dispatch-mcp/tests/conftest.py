"""Shared fixtures: every test starts and ends with a clean runtime."""

from __future__ import annotations

import pytest

from dispatch_mcp import idempotency, runtime


@pytest.fixture(autouse=True)
def reset_runtime():
    """Clear the injected client and restore default runtime flags."""
    runtime.set_client(None)
    runtime.set_read_only(False)
    runtime.set_max_rows(runtime.DEFAULT_MAX_ROWS)
    runtime.reset_tool_scope()
    runtime.reset_metrics()
    idempotency.reset()
    yield
    runtime.set_client(None)
    runtime.set_read_only(False)
    runtime.set_max_rows(runtime.DEFAULT_MAX_ROWS)
    runtime.reset_tool_scope()
    runtime.reset_metrics()
    idempotency.reset()

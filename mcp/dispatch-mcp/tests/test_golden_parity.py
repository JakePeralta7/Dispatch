"""Golden parity: the MCP tool surface and the error-code mapping never drift.

``tests/golden/tools.json`` pins every registered tool's input/output schema,
annotations and description; ``tests/golden/error_codes.json`` pins the
``DispatchMcpError`` code produced for each HTTP status (plus the transport and
read-only cases). The files are deterministic (sorted keys, no timestamps) and
pin the single dispatch-client stack.

Regenerate ``tools.json`` after an intentional tool-surface change with::

    python tests/test_golden_parity.py
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from dispatch_mcp import runtime
from dispatch_mcp.client import DispatchClient

GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
TOOLS_GOLDEN = GOLDEN_DIR / "tools.json"
TOOL_ORDER_GOLDEN = GOLDEN_DIR / "tool_order.json"
CONTEXT_GOLDEN = GOLDEN_DIR / "context_surface.json"
ERRORS_GOLDEN = GOLDEN_DIR / "error_codes.json"

ERROR_BODY = {
    "type": "about:blank",
    "title": "Demo problem",
    "detail": "demo message",
    "code": "demo_code",
    "request_id": "req-demo",
    "errors": [{"field": "name", "code": "invalid", "detail": "bad"}],
}
STATUSES = (400, 401, 403, 404, 409, 418, 422, 429, 500, 502, 503, 504)
URL = "https://dispatch.invalid"


def _clean(value: Any) -> Any:
    """Drop nulls recursively so a golden file only records real surface."""
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


def tool_snapshot() -> dict[str, Any]:
    """Deterministic snapshot of every registered MCP tool."""
    from dispatch_mcp import helpers

    helpers.register_writes()
    snapshot: dict[str, Any] = {}
    for tool in asyncio.run(runtime.mcp.list_tools()):
        dumped = tool.model_dump(mode="json")
        snapshot[tool.name] = _clean(
            {
                "title": dumped.get("title"),
                "description": dumped.get("description"),
                "input_schema": dumped.get("input_schema"),
                "output_schema": dumped.get("output_schema"),
                "annotations": dumped.get("annotations"),
            }
        )
    return snapshot


def tool_order() -> list[str]:
    """Deterministic order of every tool (the order tools/list returns)."""
    from dispatch_mcp import helpers

    helpers.register_writes()
    return [tool.name for tool in asyncio.run(runtime.mcp.list_tools())]


def context_snapshot() -> dict[str, Any]:
    """Deterministic snapshot of resources, resource templates and prompts."""
    resources = asyncio.run(runtime.mcp.list_resources())
    templates = asyncio.run(runtime.mcp.list_resource_templates())
    prompts = asyncio.run(runtime.mcp.list_prompts())
    return _clean(
        {
            "resources": [
                {
                    "uri": str(resource.uri),
                    "name": resource.name,
                    "title": resource.title,
                    "description": resource.description,
                    "mime_type": resource.mime_type,
                }
                for resource in resources
            ],
            "resource_templates": [
                {
                    "uri_template": template.uri_template,
                    "name": template.name,
                    "title": template.title,
                    "description": template.description,
                    "mime_type": template.mime_type,
                }
                for template in templates
            ],
            "prompts": [
                {
                    "name": prompt.name,
                    "title": prompt.title,
                    "description": prompt.description,
                    "arguments": [
                        {
                            "name": argument.name,
                            "description": argument.description,
                            "required": argument.required,
                        }
                        for argument in (prompt.arguments or [])
                    ],
                }
                for prompt in prompts
            ],
        }
    )


def _facade(transport: Any) -> DispatchClient:
    return DispatchClient(URL, api_token="secret-token", transport=transport)


def _error_transport(status: int) -> Any:
    from dispatch_client.testing import FakeTransport
    from dispatch_client.testing import make_response as client_response

    return FakeTransport([client_response(status, json=ERROR_BODY)])


def _transport_failure() -> Any:
    from dispatch_client.testing import FakeTransport

    return FakeTransport([httpx.ConnectError("connection refused")])


def _call(client: DispatchClient, method: str = "POST", path: str = "/workspaces") -> None:
    @runtime.dispatch_errors
    def run() -> None:
        client.request(method, path, json={"name": "Ops"})

    run()


def _error_code(status: int) -> str:
    client = _facade(_error_transport(status))
    with pytest.raises(Exception) as caught:  # noqa: B017 - the code is the contract
        _call(client)
    return getattr(caught.value, "code", type(caught.value).__name__)


def _golden_errors() -> dict[str, str]:
    return json.loads(ERRORS_GOLDEN.read_text(encoding="utf-8"))


def test_tool_schemas_match_the_golden_snapshot() -> None:
    golden = json.loads(TOOLS_GOLDEN.read_text(encoding="utf-8"))
    assert tool_snapshot() == golden


def test_tool_order_matches_the_golden_snapshot() -> None:
    golden = json.loads(TOOL_ORDER_GOLDEN.read_text(encoding="utf-8"))
    assert tool_order() == golden
    # Deterministic: a second listing returns the same order.
    assert tool_order() == tool_order()


def test_context_surface_matches_the_golden_snapshot() -> None:
    golden = json.loads(CONTEXT_GOLDEN.read_text(encoding="utf-8"))
    assert context_snapshot() == golden


@pytest.mark.parametrize("status", STATUSES)
def test_error_code_for_status_matches_golden(status: int) -> None:
    assert _error_code(status) == _golden_errors()[str(status)]


def test_transport_error_code_matches_golden() -> None:
    client = _facade(_transport_failure())
    with pytest.raises(Exception) as caught:  # noqa: B017 - the code is the contract
        _call(client)
    assert (
        getattr(caught.value, "code", type(caught.value).__name__) == _golden_errors()["transport"]
    )


def test_read_only_error_code_matches_golden() -> None:
    runtime.set_read_only(True)
    client = _facade(_error_transport(200))
    with pytest.raises(Exception) as caught:  # noqa: B017 - the code is the contract
        _call(client)
    assert (
        getattr(caught.value, "code", type(caught.value).__name__) == _golden_errors()["read_only"]
    )


def test_error_codes_are_identical_on_the_active_backend() -> None:
    # One assertion that names the backend in the failure message; the
    # parametrized cases above are the byte-level comparison.
    labels = {str(status): _error_code(status) for status in STATUSES}
    assert labels == {key: value for key, value in _golden_errors().items() if key.isdigit()}


if __name__ == "__main__":
    # Snapshot the full surface including writes (conftest clears read-only
    # in tests; a standalone regeneration must do the same).
    runtime.set_read_only(False)
    TOOLS_GOLDEN.write_text(
        json.dumps(tool_snapshot(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    TOOL_ORDER_GOLDEN.write_text(
        json.dumps(tool_order(), indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    CONTEXT_GOLDEN.write_text(
        json.dumps(context_snapshot(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"wrote {TOOLS_GOLDEN}, {TOOL_ORDER_GOLDEN} and {CONTEXT_GOLDEN}")

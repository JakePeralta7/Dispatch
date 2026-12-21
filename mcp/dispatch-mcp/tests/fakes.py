"""Test doubles for the HTTP seam (no network)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import httpx

from dispatch_mcp import operations, plugins, runtime
from dispatch_mcp.client import ExecutionResult
from dispatch_mcp.client import list_page as _client_list_page
from dispatch_mcp.results import ListResult
from dispatch_mcp.server import Settings


@dataclass
class RecordedCall:
    """One call recorded by the fake client."""

    method: str
    path: str
    params: dict[str, Any] | None = None
    json: dict[str, Any] | None = None
    content: bytes | None = None
    idempotency_key: str | None = None


def make_response(
    payload: Any = None,
    *,
    status: int = 200,
    headers: dict[str, str] | None = None,
    text: str | None = None,
) -> httpx.Response:
    """Build a real httpx.Response so status/JSON handling is exercised."""
    request = httpx.Request("GET", "https://dispatch.invalid/api/v1")
    if text is not None:
        return httpx.Response(status, headers=headers, text=text, request=request)
    return httpx.Response(status, headers=headers, json=payload, request=request)


@dataclass
class FakeClient:
    """Mirrors the DispatchClient surface used by helpers/_shared (no network).

    Responses are queued like httpx responses; non-2xx responses raise the
    same coded DispatchMcpError a real DispatchClient would raise, non-GET
    requests are refused in read-only mode (mirroring client.py), and
    list_page delegates to the real client envelope logic.
    """

    responses: list[httpx.Response] = field(default_factory=list)
    calls: list[RecordedCall] = field(default_factory=list)

    def queue(self, *responses: httpx.Response) -> FakeClient:
        self.responses.extend(responses)
        return self

    def request_response(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        content: bytes | None = None,
        idempotency_key: str | None = None,
    ) -> httpx.Response:
        if method.upper() != "GET" and not plugins.is_read_only_safe_request(
            method=method, path=path
        ):
            runtime.ensure_writes_allowed()
        self.calls.append(RecordedCall(method, path, params, json, content, idempotency_key))
        resp = self.responses.pop(0) if self.responses else make_response({})
        if resp.request is None:
            resp.request = httpx.Request(method, "https://dispatch.invalid/api/v1")
        if resp.status_code >= 400:
            error = httpx.HTTPStatusError(
                f"HTTP {resp.status_code}", request=resp.request, response=resp
            )
            raise runtime.dispatch_error_from_http(error) from error
        return resp

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        resp = self.request_response(method, path, params=params, json=json)
        if resp.status_code == 204 or not resp.content:
            return {"success": True, "status": resp.status_code}
        try:
            return resp.json()
        except ValueError:
            return {"success": True, "status": resp.status_code}

    def list_page(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        page: int = 1,
        limit: int = 20,
        items_key: str | None = None,
    ) -> ListResult:
        return _client_list_page(
            self,  # type: ignore[arg-type]
            method,
            path,
            params=params,
            page=page,
            limit=limit,
            items_key=items_key,
        )

    def execute(
        self,
        operation_id: str,
        *,
        path_params: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
        body: Any = None,
        idempotency_key: str | None = None,
    ) -> ExecutionResult:
        """Mirror the facade's execute over the queued httpx responses."""
        declared = operations.route(operation_id)
        path = operations.render_path(declared.path, path_params)
        params = None if not query else dict(query)
        payload = body if body is None or isinstance(body, dict) else None
        raw = body if isinstance(body, bytes) else None
        resp = self.request_response(
            declared.method,
            path,
            params=params,
            json=payload,
            content=raw,
            idempotency_key=idempotency_key,
        )
        data = None if resp.status_code == 204 or not resp.content else resp.json()
        return ExecutionResult(
            operation_id=operation_id,
            status=resp.status_code,
            data=data,
            headers=dict(resp.headers),
            request_id=resp.headers.get("x-request-id"),
        )


def make_settings(**overrides: Any) -> Settings:
    """Build Settings with test defaults."""
    values: dict[str, Any] = {
        "url": "https://dispatch.invalid",
        "api_token": "secret-token",
        "timeout": 30.0,
        "read_only": False,
        "max_rows": 100,
    }
    values.update(overrides)
    return Settings(**values)


def call_tool(name: str, arguments: dict[str, Any]) -> Any:
    """Invoke a registered MCP tool synchronously (tests only)."""
    return asyncio.run(runtime.mcp.call_tool(name, arguments))


__all__ = [
    "FakeClient",
    "RecordedCall",
    "call_tool",
    "make_response",
    "make_settings",
]

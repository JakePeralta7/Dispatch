"""The only place dispatch-mcp talks HTTP.

The module is a compatibility facade. Its public surface is unchanged from the
original httpx implementation (``DispatchClient`` with ``request``,
``request_response``, ``list_page`` and ``close`` plus ``create_transport``,
``json_body``, ``validate_page``, ``pagination_params`` and ``list_page``), so
the domain helpers never had to change shape.

Two backends implement that surface:

* ``dispatch_client`` (the shared Dispatch Python client) when it is
  importable: every route resolves to a declared operation in
  :mod:`dispatch_mcp.operations` (or a lazily registered compatibility
  operation), and execution goes through the client's registry, plugin chain,
  error hierarchy and transport.
* the original httpx implementation otherwise, kept verbatim as the
  pre-publish fallback. It is deleted in the post-publish pin commit (O3),
  not here.

All paths are joined onto ``{DISPATCH_URL}/api/v1``.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from dispatch_mcp import operations, runtime
from dispatch_mcp._version import __version__
from dispatch_mcp.results import ListResult, json_value, list_result


def _load_dispatch_client() -> Any:
    """Import the shared client when installed; ``None`` on the fallback path."""
    try:
        return importlib.import_module("dispatch_client")
    except ImportError:  # pragma: no cover - exercised by the fallback pytest run
        return None


_dispatch_client: Any = _load_dispatch_client()

MAX_PAGE_LIMIT = runtime.DEFAULT_MAX_ROWS

_DEFAULT_LIMITS = httpx.Limits(
    max_connections=20,
    max_keepalive_connections=5,
    keepalive_expiry=30.0,
)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


class PageClient(Protocol):
    """Minimal client surface the pagination envelope needs."""

    def request_response(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> httpx.Response: ...


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    """Backend-neutral outcome of one operation execution."""

    operation_id: str
    status: int
    data: Any
    headers: dict[str, str]
    request_id: str | None = None


def dispatch_client_available() -> bool:
    """Whether the shared ``dispatch_client`` package is importable."""
    return _dispatch_client is not None


def create_transport(*, verify: bool = True, limits: httpx.Limits | None = None) -> Any:
    """Create the HTTP transport with pooling and the requested TLS policy.

    With ``dispatch_client`` installed this is its ``HttpxSyncTransport``
    (TLS verification is permanently on there). The legacy httpx transport is
    kept for the fallback path and for an explicit ``verify=False``.
    """
    if _dispatch_client is not None and verify:
        return _dispatch_client.HttpxSyncTransport()
    return httpx.HTTPTransport(verify=verify, limits=limits or _DEFAULT_LIMITS)


def json_body(resp: httpx.Response) -> dict[str, Any]:
    """Return a JSON object, or a small success envelope for empty bodies."""
    if resp.status_code == 204 or not resp.content:
        return {"success": True, "status": resp.status_code}
    try:
        payload = resp.json()
    except ValueError:
        return {"success": True, "status": resp.status_code}
    if isinstance(payload, dict):
        return payload
    return {"items": payload, "status": resp.status_code}


def validate_page(page: int, limit: int, max_rows: int | None = None) -> tuple[int, int]:
    """Validate and clamp the page/limit pair used by paginated list tools."""
    if not isinstance(page, int) or isinstance(page, bool) or page < 1:
        raise ValueError(f"page: must be >= 1 (got {page!r})")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError(f"limit: must be >= 1 (got {limit!r})")
    cap = runtime.get_max_rows() if max_rows is None else max_rows
    return page, min(limit, cap)


def pagination_params(page: int | None = None, limit: int | None = None) -> dict[str, Any]:
    """Build page/limit query params, clamping limit to the cap."""
    params: dict[str, Any] = {}
    if page is not None:
        if page < 1:
            raise ValueError(f"page: must be >= 1 (got {page})")
        params["page"] = page
    if limit is not None:
        if limit < 1:
            raise ValueError(f"limit: must be >= 1 (got {limit})")
        params["limit"] = min(limit, runtime.get_max_rows())
    return params


def _header_total(resp: httpx.Response) -> int | None:
    raw = resp.headers.get("x-total-count")
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except TypeError, ValueError:
        return None


def _body_total(body: Any) -> int | None:
    if not isinstance(body, dict):
        return None
    value = body.get("total_count")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _extract_rows(
    body: Any, items_key: str | None = None
) -> tuple[list[dict[str, Any]], int | None]:
    """Normalize Dispatch Items envelopes and bare arrays."""
    if isinstance(body, list):
        return body, None
    if not isinstance(body, dict):
        return [], None

    keys: list[str] = []
    if items_key:
        keys.append(items_key)
    keys.extend(("items", "data", "workflow_runs", "workflows", "jobs"))
    for key in keys:
        value = body.get(key)
        if isinstance(value, list):
            return value, _body_total(body)
    return [], _body_total(body)


def list_page(
    client: PageClient,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    page: int = 1,
    limit: int = 50,
    items_key: str | None = None,
) -> ListResult:
    """Fetch one page plus a probe row and return the standard envelope.

    Requesting limit + 1 rows makes has_more reliable even when the server
    omits a total count. total_count prefers the x-total-count header and
    falls back to a body total_count, else None. Dispatch list endpoints
    return an Items envelope ({"items": [...]}) with no total, so
    total_count is usually None there.
    """
    page, limit = validate_page(page, limit)
    query = dict(params or {})
    query["page"] = page
    query["limit"] = limit + 1
    resp = client.request_response(method, path, params=query)
    body: Any = resp.json() if resp.content else []
    rows, body_total = _extract_rows(body, items_key)
    total = _header_total(resp)
    if total is None:
        total = body_total
    return list_result(
        rows,
        page=page,
        limit=limit,
        total_count=total,
        query_id=runtime.current_query_id() or runtime.new_correlation_id(),
    )


class _LegacyDispatchClient:
    """HTTP client for the Dispatch REST API (base URL includes /api/v1)."""

    def __init__(
        self,
        base_url: str,
        *,
        api_token: str = "",
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        verify: bool = True,
    ) -> None:
        normalized = base_url.strip().rstrip("/")
        if not normalized:
            raise ValueError("base_url: must not be empty")
        if not normalized.endswith("/api/v1"):
            normalized = f"{normalized}/api/v1"
        self.base_url = normalized
        self.timeout = timeout
        self._secrets: tuple[str, ...] = (api_token,) if api_token else ()
        headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": f"dispatch-mcp/{__version__}",
        }
        if api_token:
            headers["Authorization"] = f"Bearer {api_token}"
        client_kwargs: dict[str, Any] = {
            "base_url": normalized,
            "headers": headers,
            "timeout": timeout,
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        else:
            client_kwargs["verify"] = verify
        self._client = httpx.Client(**client_kwargs)

    def request_response(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Send a request and return the response, raising on non-2xx.

        Non-GET methods are refused in read-only mode. HTTP errors are
        translated from Dispatch {code, message, fields} bodies into a
        coded DispatchMcpError; transport errors propagate for the
        dispatch_errors decorator to map.
        """
        if method.upper() != "GET":
            runtime.ensure_writes_allowed()
        url = path if path.startswith("/") else f"/{path}"
        resp = self._client.request(method, url, params=params, json=json)
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise runtime.dispatch_error_from_http(exc, secrets=self._secrets) from exc
        return resp

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        """Send a request and return the parsed JSON body.

        Empty bodies (for example 204 deletes) return a small success
        envelope {"success": True, "status": <code>}.
        """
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
        limit: int = 50,
        items_key: str | None = None,
    ) -> ListResult:
        """Fetch one page and return the standard ListResult envelope."""
        return list_page(
            self,
            method,
            path,
            params=params,
            page=page,
            limit=limit,
            items_key=items_key,
        )

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()


class _RecordingTransport:
    """Record the last raw response so error mapping can reuse its body.

    ``dispatch_client`` parses an error envelope once and raises a typed
    error; the facade still needs the raw status/body to reproduce the legacy
    ``DispatchMcpError`` code and message byte-for-byte. The transport is the
    only layer that sees both.
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.last_response: Any = None

    def send(self, request: Any) -> Any:
        self.last_response = None
        response = self._inner.send(request)
        self.last_response = response
        return response

    def close(self) -> None:
        self._inner.close()


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, default=str, separators=(",", ":")).encode("utf-8")


def _decode_response(resp: httpx.Response) -> Any:
    if resp.status_code == 204 or not resp.content:
        return None
    try:
        return resp.json()
    except ValueError:
        return None


class DispatchClient:
    """Compatibility facade over dispatch-client (or the legacy httpx client).

    The constructor and the public methods keep the original signatures. When
    ``dispatch_client`` is importable the instance is backed by its
    ``DispatchClient``; the legacy client stays available as the fallback.
    """

    def __init__(
        self,
        base_url: str,
        *,
        api_token: str = "",
        timeout: float = 30.0,
        transport: Any = None,
        verify: bool = True,
    ) -> None:
        normalized = base_url.strip().rstrip("/")
        if not normalized:
            raise ValueError("base_url: must not be empty")
        self.timeout = timeout
        self._secrets: tuple[str, ...] = (api_token,) if api_token else ()
        self._legacy: _LegacyDispatchClient | None = None
        self._dispatch: Any = None
        self._recorded: _RecordingTransport | None = None
        self._adhoc: dict[tuple[str, str], str] = {}
        self._adhoc_count = 0

        use_dispatch = (
            _dispatch_client is not None
            and verify
            and not isinstance(transport, httpx.BaseTransport)
        )
        if use_dispatch:
            self._init_dispatch(
                normalized, api_token=api_token, timeout=timeout, transport=transport
            )
        else:
            self._legacy = _LegacyDispatchClient(
                normalized,
                api_token=api_token,
                timeout=timeout,
                transport=transport,
                verify=verify,
            )
            self.base_url = self._legacy.base_url

    # -- construction -----------------------------------------------------

    def _init_dispatch(
        self,
        base_url: str,
        *,
        api_token: str,
        timeout: float,
        transport: Any,
    ) -> None:
        dispatch_transport = (
            transport if transport is not None else _dispatch_client.HttpxSyncTransport()
        )
        self._recorded = _RecordingTransport(dispatch_transport)
        # The registry object is held by the executor, so compatibility calls
        # for routes outside the table can register their operation lazily.
        self._registry = operations.build_registry()
        from dispatch_mcp.plugins import consumer_plugins

        allow_insecure_http, allow_private_network = _url_permissions(base_url)
        self._dispatch = _dispatch_client.DispatchClient(
            base_url=base_url,
            token=SecretStr(api_token),
            timeout=_dispatch_client.Timeout(
                read=min(timeout, _dispatch_client.MAX_TIMEOUT_SECONDS)
            ),
            # The MCP keeps the legacy no-retry behaviour; retries stay the
            # executor's concern when a consumer opts in.
            retry=_dispatch_client.RetryPolicy(max_attempts=1),
            plugins=consumer_plugins(),
            registry=self._registry,
            transport=self._recorded,
            allow_insecure_http=allow_insecure_http,
            allow_private_network=allow_private_network,
        )
        self.base_url = self._dispatch.base_url

    # -- error mapping ----------------------------------------------------

    def _map_error(self, exc: Exception) -> runtime.DispatchMcpError:
        """Map a dispatch-client error back to the legacy MCP error codes."""
        cause: BaseException | None = exc
        seen: set[int] = set()
        while cause is not None and id(cause) not in seen:
            seen.add(id(cause))
            if isinstance(cause, runtime.DispatchMcpError):
                return cause
            cause = cause.__cause__

        if _dispatch_client is not None and isinstance(exc, _dispatch_client.TransportError):
            return runtime.DispatchMcpError(
                "UPSTREAM_ERROR", runtime.safe_message(exc, secrets=self._secrets)
            )
        if _dispatch_client is not None and isinstance(exc, _dispatch_client.ConfigurationError):
            return runtime.DispatchMcpError(
                "CONFIG_ERROR", runtime.safe_message(exc, secrets=self._secrets)
            )
        if _dispatch_client is not None and isinstance(exc, _dispatch_client.DispatchClientError):
            status = getattr(exc, "status", None)
            if (
                isinstance(status, int)
                and not isinstance(status, bool)
                and 400 <= status < 600
                and not isinstance(exc, _dispatch_client.ProtocolError)
            ):
                # dispatch-client's typed error already carries the redacted
                # message and fields; never re-parse the recorded raw body.
                return runtime.dispatch_error_from_parts(
                    status=status,
                    code=getattr(exc, "code", None),
                    message=getattr(exc, "message", None),
                    fields=getattr(exc, "fields", None),
                    secrets=self._secrets,
                )
            response = self._recorded.last_response if self._recorded is not None else None
            if response is not None and 400 <= response.status_code < 600:
                # Non-envelope bodies (ProtocolError) keep the legacy raw-text
                # fallback, with configured secrets redacted before returning.
                request = httpx.Request("GET", "https://dispatch.invalid/api/v1")
                raw = httpx.Response(
                    response.status_code,
                    headers=dict(response.headers),
                    content=response.content,
                    request=request,
                )
                try:
                    raw.raise_for_status()
                except httpx.HTTPStatusError as http_error:
                    return runtime.dispatch_error_from_http(http_error, secrets=self._secrets)
            return runtime.DispatchMcpError(
                "HTTP_ERROR", runtime.safe_message(exc, secrets=self._secrets)
            )

        response = self._recorded.last_response if self._recorded is not None else None
        if response is not None and 400 <= response.status_code < 600:
            request = httpx.Request("GET", "https://dispatch.invalid/api/v1")
            raw = httpx.Response(
                response.status_code,
                headers=dict(response.headers),
                content=response.content,
                request=request,
            )
            try:
                raw.raise_for_status()
            except httpx.HTTPStatusError as http_error:
                return runtime.dispatch_error_from_http(http_error, secrets=self._secrets)
        return runtime.DispatchMcpError(
            "HTTP_ERROR", runtime.safe_message(exc, secrets=self._secrets)
        )

    # -- operation execution ---------------------------------------------

    def _ensure_adhoc_operation(self, method: str, path: str) -> tuple[str, dict[str, str]]:
        key = (method.upper(), path)
        cached = self._adhoc.get(key)
        if cached is not None:
            return cached, {}

        operation_id = f"mcp.dynamic.{self._adhoc_count}"
        self._adhoc_count += 1
        safe = method.upper() in _SAFE_METHODS
        self._registry.register(
            _dispatch_client.Operation(
                id=operation_id,
                method=method.upper(),
                path=path,
                resource="dynamic",
                required_scope=_dispatch_client.Scope.READ
                if safe
                else _dispatch_client.Scope.WRITE,
                request_model=None,
                response_model=operations.AnyJson,
                path_params=(),
                retry_safe=safe,
                summary="dispatch-mcp compatibility route",
            )
        )
        self._adhoc[key] = operation_id
        return operation_id, {}

    def _execute_route(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> ExecutionResult:
        resolved = operations.resolve(method, path)
        if resolved is not None:
            operation_id = resolved.operation_id
            path_params = resolved.path_params
        else:
            operation_id, path_params = self._ensure_adhoc_operation(method, path)
        return self.execute(
            operation_id,
            path_params=path_params,
            query=params,
            body=json,
        )

    def execute(
        self,
        operation_id: str,
        *,
        path_params: dict[str, Any] | None = None,
        query: Any = None,
        body: Any = None,
        idempotency_key: str | None = None,
    ) -> ExecutionResult:
        """Execute one declared operation through the active backend."""
        if self._dispatch is None:
            assert self._legacy is not None
            declared = operations.route(operation_id)
            path = operations.render_path(declared.path, path_params)
            params = None if not query else dict(query)
            payload = _legacy_body(body)
            resp = self._legacy.request_response(declared.method, path, params=params, json=payload)
            return ExecutionResult(
                operation_id=operation_id,
                status=resp.status_code,
                data=_decode_response(resp),
                headers=dict(resp.headers),
                request_id=resp.headers.get("x-request-id"),
            )

        if self._recorded is not None:
            self._recorded.last_response = None
        try:
            result = self._dispatch.execute(
                operation_id,
                path_params=path_params,
                query=query,
                body=_dispatch_body(body),
                idempotency_key=idempotency_key,
            )
        except _dispatch_client.DispatchClientError as exc:
            raise self._map_error(exc) from exc
        return ExecutionResult(
            operation_id=result.operation_id,
            status=result.status,
            data=result.data,
            headers=dict(result.headers),
            request_id=result.request_id,
        )

    # -- compatibility surface -------------------------------------------

    def request_response(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Send a request and return an httpx-shaped response, raising on error."""
        if self._dispatch is None:
            assert self._legacy is not None
            return self._legacy.request_response(method, path, params=params, json=json)

        if method.upper() != "GET":
            runtime.ensure_writes_allowed()
        normalized_path = path if path.startswith("/") else f"/{path}"
        result = self._execute_route(method, normalized_path, params=params, json=json)
        content = b"" if result.data is None else _json_bytes(json_value(result.data))
        return httpx.Response(
            result.status,
            headers=result.headers,
            content=content,
            request=httpx.Request(
                method.upper(),
                self.base_url + (path if path.startswith("/") else f"/{path}"),
            ),
        )

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        """Send a request and return the parsed JSON body (success envelope if empty)."""
        if self._dispatch is None:
            assert self._legacy is not None
            return self._legacy.request(method, path, params=params, json=json)
        if self._recorded is not None:
            self._recorded.last_response = None
        try:
            response = self.request_response(method, path, params=params, json=json)
        except runtime.DispatchMcpError as exc:
            # dispatch-client validates 2xx bodies against the operation's
            # response model. The legacy contract returns whatever JSON the
            # server sent (a list stays a list) and a success envelope for an
            # empty body, so reproduce it from the recorded raw response.
            # Anything else (a pre-send guard such as READ_ONLY, a plugin
            # error) keeps its own error: only a protocol rejection of a
            # response that was actually sent is converted.
            recorded = self._recorded.last_response if self._recorded is not None else None
            if (
                recorded is None
                or not 200 <= recorded.status_code < 300
                or not isinstance(exc.__cause__, _dispatch_client.ProtocolError)
            ):
                raise
            status, content = recorded.status_code, recorded.content
        else:
            status, content = response.status_code, response.content
        if status == 204 or not content:
            return {"success": True, "status": status}
        try:
            return httpx.Response(status, content=content).json()
        except ValueError:
            return {"success": True, "status": status}

    def list_page(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        page: int = 1,
        limit: int = 50,
        items_key: str | None = None,
    ) -> ListResult:
        """Fetch one page and return the standard ListResult envelope."""
        return list_page(
            self,
            method,
            path,
            params=params,
            page=page,
            limit=limit,
            items_key=items_key,
        )

    def close(self) -> None:
        """Close the active backend."""
        if self._dispatch is not None:
            self._dispatch.close()
        elif self._legacy is not None:
            self._legacy.close()


def _url_permissions(base_url: str) -> tuple[bool, bool]:
    """Derive dispatch-client's URL opt-ins from the operator-configured URL.

    The configured URL is the trust boundary: an operator pointed the MCP at
    this Dispatch instance (local ``http://127.0.0.1``, a compose service name,
    ``host.docker.internal`` or a private address). ``UrlGuardPlugin`` still
    pins every request to exactly that origin, so allowing the configured
    origin's network type does not broaden where requests can go. Plain http
    is only accepted because the operator configured it explicitly.
    """
    parts = urlsplit(base_url)
    return parts.scheme == "http", True


def _dispatch_body(body: Any) -> Any:
    """Serialize mapping bodies exactly like the legacy httpx client.

    ``dispatch_client`` serializes a mapping with ``json.dumps`` defaults
    (``", "``/``": "``); the MCP's pinned wire format is httpx's compact JSON,
    so mappings are pre-encoded to bytes (the executor passes bytes through).
    """
    if isinstance(body, Mapping):
        return json.dumps(dict(body), separators=(",", ":")).encode("utf-8")
    return body


def _legacy_body(body: Any) -> dict[str, Any] | None:
    """Normalize an operation body for the legacy httpx client."""
    if body is None:
        return None
    if isinstance(body, Mapping):
        return dict(body)
    dump = getattr(body, "model_dump", None)
    if callable(dump):
        dumped = dump(mode="json", exclude_unset=True)
        if isinstance(dumped, dict):
            return dumped
    raise ValueError(f"unsupported request body for the legacy client: {type(body).__name__}")


__all__ = [
    "MAX_PAGE_LIMIT",
    "DispatchClient",
    "ExecutionResult",
    "create_transport",
    "dispatch_client_available",
    "json_body",
    "list_page",
    "pagination_params",
    "validate_page",
]

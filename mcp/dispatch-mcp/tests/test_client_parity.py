"""Transitional OOP-11 F6 pre-cutover MCP client parity ratchet.

This module pins the two things the O3 cutover must keep identical while
``dispatch-mcp`` still carries both backends:

* the MCP route table against the ``dispatch-client`` operation registry, and
* the legacy httpx backend against the ``dispatch-client`` backend of the
  ``DispatchClient`` compatibility facade (return shapes, pagination
  envelopes and error mapping).

It is transitional: the legacy half disappears in F6b, so nothing here may
require ``_LegacyDispatchClient`` to exist by name. Groups B and D skip when
``dispatch-client`` is not installed; the plain fallback tier still runs
Groups A and C.

The module needs no database, no network and no wall clock: every request is
answered by an in-process transport.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx

from dispatch_mcp import operations, runtime
from dispatch_mcp.client import DispatchClient, dispatch_client_available
from dispatch_mcp.runtime import DispatchMcpError

BASE = "https://dispatch.invalid/api/v1"
TOKEN = "parity-secret-token-0123456789"

requires_dispatch_client = pytest.mark.skipif(
    not dispatch_client_available(), reason="dispatch-client is not installed"
)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

# (status, body, expected). A non-JSON 2xx body is outside the Dispatch
# contract (the API always answers JSON or 204), so it is not in the matrix.
RETURN_SHAPES: tuple[tuple[int, Any, Any], ...] = (
    (200, {"id": 1}, {"id": 1}),
    (200, [{"id": 1}, {"id": 2}], [{"id": 1}, {"id": 2}]),
    (201, {"id": 1}, {"id": 1}),
    (204, None, {"success": True, "status": 204}),
    (200, None, {"success": True, "status": 200}),
)
RETURN_SHAPE_IDS = ("object-200", "list-200", "object-201", "empty-204", "empty-200")


def make_client(**kwargs: Any) -> DispatchClient:
    """Build a facade over whichever backend is installed."""
    kwargs.setdefault("api_token", TOKEN)
    return DispatchClient("https://dispatch.invalid", **kwargs)


def operation_ids() -> list[str]:
    """Every string constant declared on ``operations.Operations``."""
    return [
        value
        for name, value in vars(operations.Operations).items()
        if not name.startswith("_") and isinstance(value, str)
    ]


class TestRouteTable:
    """Group A: route table self-consistency (no dispatch-client needed)."""

    def test_operation_ids_and_routes_are_unique(self) -> None:
        assert len({route.operation_id for route in operations.ROUTES}) == len(operations.ROUTES)
        assert len({(route.method, route.path) for route in operations.ROUTES}) == len(
            operations.ROUTES
        )

    def test_every_operations_constant_is_declared_exactly_once(self) -> None:
        declared = [route.operation_id for route in operations.ROUTES]
        for operation_id in operation_ids():
            assert declared.count(operation_id) == 1, operation_id

    @pytest.mark.parametrize("declared", operations.ROUTES, ids=lambda route: route.operation_id)
    def test_every_route_round_trips_through_resolution(self, declared: operations.Route) -> None:
        dummy = dict.fromkeys(declared.path_params, "1")
        rendered = operations.render_path(declared.path, dummy)

        resolved = operations.resolve(declared.method, rendered)
        assert resolved is not None
        assert resolved.operation_id == declared.operation_id
        assert resolved.path_params == dummy
        assert operations.route(declared.operation_id) == declared

        taken = {route.method for route in operations.ROUTES if route.path == declared.path}
        wrong = next(
            method
            for method in ("GET", "POST", "PUT", "PATCH", "DELETE", "TRACE")
            if method not in taken
        )
        assert operations.resolve(wrong, rendered) is None


class TestRegistryParity:
    """Group B: the MCP table against the dispatch-client registry."""

    @requires_dispatch_client
    def test_registry_is_valid_and_covers_every_mcp_route(self) -> None:
        registry = operations.build_registry()
        registry.validate()

        registry_ids = set(registry.ids())
        mcp_ids = {route.operation_id for route in operations.ROUTES}
        assert mcp_ids <= registry_ids

        from dispatch_client import Scope

        for declared in operations.ROUTES:
            operation = registry.get(declared.operation_id)
            assert operation.method == declared.method
            assert operation.path == declared.path
            assert operation.path_params == declared.path_params
            expected_scope = Scope.READ if declared.method in SAFE_METHODS else Scope.WRITE
            assert operation.required_scope is expected_scope

        # No orphan extension: every mcp.* operation is declared in the table.
        extension_ids = {
            operation_id for operation_id in registry_ids if operation_id.startswith("mcp.")
        }
        assert extension_ids <= mcp_ids


class TestReturnShape:
    """Group C: the public request contract of the active backend."""

    @pytest.mark.parametrize(("status", "body", "expected"), RETURN_SHAPES, ids=RETURN_SHAPE_IDS)
    @respx.mock
    def test_request_returns_the_contract_shape(
        self, status: int, body: Any, expected: Any
    ) -> None:
        route = respx.get(f"{BASE}/workspaces")
        if body is None:
            route.respond(status_code=status, text="")
        else:
            route.respond(status_code=status, json=body)
        client = make_client()
        try:
            assert client.request("GET", "/workspaces") == expected
        finally:
            client.close()


def _httpx_handler(status: int, body: Any, headers: dict[str, str] | None = None) -> Any:
    """Script one httpx response for the legacy backend."""

    def handler(request: httpx.Request) -> httpx.Response:
        if body is None:
            return httpx.Response(status, headers=headers, text="", request=request)
        return httpx.Response(status, headers=headers, json=body, request=request)

    return handler


def _raw_response(status: int, body: Any, headers: dict[str, str] | None = None) -> Any:
    """Script one RawResponse for the dispatch-client backend."""
    from dispatch_client.testing import make_response

    return make_response(status, body, headers)


def _both_backends(
    *,
    status: int,
    body: Any,
    headers: dict[str, str] | None = None,
    token: str = TOKEN,
) -> tuple[DispatchClient, DispatchClient]:
    """Build one legacy and one dispatch-client facade for the same response."""
    from dispatch_client.testing import FakeTransport

    legacy = DispatchClient(
        "https://dispatch.invalid",
        api_token=token,
        transport=httpx.MockTransport(_httpx_handler(status, body, headers)),
    )
    dispatch = DispatchClient(
        "https://dispatch.invalid",
        api_token=token,
        transport=FakeTransport([_raw_response(status, body, headers)]),
    )
    return legacy, dispatch


class TestCrossBackendAgreement:
    """Group D: both backends compared in one process."""

    @requires_dispatch_client
    @pytest.mark.parametrize(("status", "body", "expected"), RETURN_SHAPES, ids=RETURN_SHAPE_IDS)
    def test_request_return_shapes_agree(self, status: int, body: Any, expected: Any) -> None:
        legacy, dispatch = _both_backends(status=status, body=body)
        try:
            legacy_value = legacy.request("GET", "/workspaces")
            dispatch_value = dispatch.request("GET", "/workspaces")
        finally:
            legacy.close()
            dispatch.close()
        assert legacy_value == expected
        assert dispatch_value == expected
        assert legacy_value == dispatch_value

    @requires_dispatch_client
    @pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 422, 429, 500])
    def test_error_mapping_agrees(self, status: int) -> None:
        body = {
            "code": f"code_{status}",
            "message": f"failure {status}",
            "fields": {"name": ["Field required"]},
        }
        legacy, dispatch = _both_backends(status=status, body=body)
        try:
            with pytest.raises(DispatchMcpError) as legacy_error:
                legacy.request("GET", "/workspaces")
            with pytest.raises(DispatchMcpError) as dispatch_error:
                dispatch.request("GET", "/workspaces")
        finally:
            legacy.close()
            dispatch.close()
        assert legacy_error.value.code == dispatch_error.value.code
        assert legacy_error.value.message == dispatch_error.value.message
        assert TOKEN not in str(legacy_error.value)
        assert TOKEN not in str(dispatch_error.value)

    @requires_dispatch_client
    def test_raw_text_error_agrees(self) -> None:
        from dispatch_client.testing import FakeTransport
        from dispatch_client.transport import RawResponse

        text = f"missing thing for {TOKEN}"
        legacy = DispatchClient(
            "https://dispatch.invalid",
            api_token=TOKEN,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(404, text=text, request=request)
            ),
        )
        dispatch = DispatchClient(
            "https://dispatch.invalid",
            api_token=TOKEN,
            transport=FakeTransport(
                [RawResponse(404, {"content-type": "text/plain"}, text.encode(), None)]
            ),
        )
        try:
            with pytest.raises(DispatchMcpError) as legacy_error:
                legacy.request("GET", "/workspaces")
            with pytest.raises(DispatchMcpError) as dispatch_error:
                dispatch.request("GET", "/workspaces")
        finally:
            legacy.close()
            dispatch.close()
        assert legacy_error.value.code == dispatch_error.value.code == "NOT_FOUND"
        assert legacy_error.value.message == dispatch_error.value.message
        assert TOKEN not in str(legacy_error.value)
        assert TOKEN not in str(dispatch_error.value)

    @requires_dispatch_client
    def test_read_only_guard_is_not_swallowed_after_a_successful_get(self) -> None:
        from dispatch_client.testing import FakeTransport

        legacy = DispatchClient(
            "https://dispatch.invalid",
            api_token=TOKEN,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"id": 1}, request=request)
            ),
        )
        dispatch = DispatchClient(
            "https://dispatch.invalid",
            api_token=TOKEN,
            transport=FakeTransport([_raw_response(200, {"id": 1})]),
        )
        try:
            assert legacy.request("GET", "/workspaces") == {"id": 1}
            assert dispatch.request("GET", "/workspaces") == {"id": 1}
            runtime.set_read_only(True)
            for client in (legacy, dispatch):
                with pytest.raises(DispatchMcpError) as caught:
                    client.request("POST", "/workspaces", json={"name": "Ops"})
                assert caught.value.code == "READ_ONLY"
        finally:
            legacy.close()
            dispatch.close()

    @requires_dispatch_client
    @pytest.mark.parametrize(
        ("body", "headers"),
        [
            ({"items": [{"id": 1}, {"id": 2}, {"id": 3}]}, {"x-total-count": "7"}),
            ({"items": [{"id": 1}], "total_count": 9}, None),
        ],
        ids=["header-total", "body-total"],
    )
    def test_list_page_envelopes_agree(self, body: Any, headers: dict[str, str] | None) -> None:
        legacy, dispatch = _both_backends(status=200, body=body, headers=headers)
        try:
            legacy_page = legacy.list_page("GET", "/workspaces", page=1, limit=2)
            dispatch_page = dispatch.list_page("GET", "/workspaces", page=1, limit=2)
        finally:
            legacy.close()
            dispatch.close()
        without_query_id = {key: value for key, value in legacy_page.items() if key != "query_id"}
        assert {
            key: value for key, value in dispatch_page.items() if key != "query_id"
        } == without_query_id

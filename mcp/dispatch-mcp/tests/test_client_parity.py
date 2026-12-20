"""Post-cutover MCP client parity ratchet.

Pins the two things the O3 cutover must keep identical:

* the MCP route table against the ``dispatch-client`` operation registry, and
* the facade's public request contract (return shapes, pagination envelopes
  and error mapping) on the single dispatch-client backend.

The module needs no database, no network and no wall clock: every request is
answered by an in-process transport.
"""

from __future__ import annotations

from typing import Any

import pytest
import respx

from dispatch_mcp import operations, runtime
from dispatch_mcp.client import DispatchClient
from dispatch_mcp.runtime import DispatchMcpError

BASE = "https://dispatch.invalid/api/v1"
TOKEN = "parity-secret-token-0123456789"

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

ERROR_CODES = {
    400: "INVALID_INPUT",
    401: "AUTH_FAILED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    422: "INVALID_INPUT",
    429: "RATE_LIMITED",
    500: "HTTP_ERROR",
}


def make_client(**kwargs: Any) -> DispatchClient:
    """Build a facade over the shared client."""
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
    """Group A: route table self-consistency."""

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
        wrong_resolved = operations.resolve(wrong, rendered)
        if (declared.method, declared.path) == ("POST", "/projects/import") and wrong == "GET":
            # The static import path is also captured by
            # GET /projects/{project_id}: the backend rejects a non-numeric
            # id and no helper issues that request. Every other route must
            # not be shadowed for a method it does not declare.
            assert wrong_resolved is not None
            assert wrong_resolved.operation_id == "projects.get"
            assert wrong_resolved.path_params == {"project_id": "import"}
        else:
            assert wrong_resolved is None


class TestRegistryParity:
    """Group B: the MCP table against the dispatch-client registry."""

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
    """Group C: the public request contract through respx."""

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


class TestClientContract:
    """Group D: the facade contract on the single dispatch-client backend."""

    @pytest.mark.parametrize(("status", "body", "expected"), RETURN_SHAPES, ids=RETURN_SHAPE_IDS)
    def test_request_return_shapes(self, status: int, body: Any, expected: Any) -> None:
        from dispatch_client.testing import FakeTransport, make_response

        client = make_client(transport=FakeTransport([make_response(status, body)]))
        try:
            assert client.request("GET", "/workspaces") == expected
        finally:
            client.close()

    @pytest.mark.parametrize("status", sorted(ERROR_CODES))
    def test_error_mapping(self, status: int) -> None:
        from dispatch_client.testing import FakeTransport, make_response

        body = {
            "type": "about:blank",
            "title": f"Failure {status}",
            "status": status,
            "detail": f"failure {status}",
            "code": f"code_{status}",
            "request_id": f"req-{status}",
            "errors": [{"field": "name", "code": "missing", "detail": "Field required"}],
        }
        client = make_client(transport=FakeTransport([make_response(status, body)]))
        try:
            with pytest.raises(DispatchMcpError) as caught:
                client.request("GET", "/workspaces")
        finally:
            client.close()
        assert caught.value.code == ERROR_CODES[status]
        assert f"failure {status}" in caught.value.message
        # The canonical errors array is grouped into the fields view for
        # every mapped status, not only 400/422.
        assert "name" in caught.value.message
        assert "Field required" in caught.value.message
        assert TOKEN not in str(caught.value)

    def test_error_mapping_ignores_legacy_message_and_fields(self) -> None:
        from dispatch_client.testing import FakeTransport, make_response

        body = {
            "code": "not_found",
            "message": "Legacy workspace missing.",
            "fields": {"name": ["Legacy required"]},
        }
        client = make_client(transport=FakeTransport([make_response(404, body)]))
        try:
            with pytest.raises(DispatchMcpError) as caught:
                client.request("GET", "/workspaces")
        finally:
            client.close()
        assert caught.value.code == "NOT_FOUND"
        assert "not_found" in caught.value.message
        assert "HTTP 404" in caught.value.message
        assert "Legacy workspace missing." not in caught.value.message
        assert "Legacy required" not in caught.value.message

    def test_raw_text_error_is_mapped_and_redacted(self) -> None:
        from dispatch_client.testing import FakeTransport
        from dispatch_client.transport import RawResponse

        text = f"missing thing for {TOKEN}"
        client = make_client(
            transport=FakeTransport(
                [RawResponse(404, {"content-type": "text/plain"}, text.encode(), None)]
            )
        )
        try:
            with pytest.raises(DispatchMcpError) as caught:
                client.request("GET", "/workspaces")
        finally:
            client.close()
        assert caught.value.code == "NOT_FOUND"
        assert "missing thing" in caught.value.message
        assert TOKEN not in str(caught.value)

    def test_read_only_guard_is_not_swallowed_after_a_successful_get(self) -> None:
        from dispatch_client.testing import FakeTransport, make_response

        client = make_client(transport=FakeTransport([make_response(200, {"id": 1})]))
        try:
            assert client.request("GET", "/workspaces") == {"id": 1}
            runtime.set_read_only(True)
            with pytest.raises(DispatchMcpError) as caught:
                client.request("POST", "/workspaces", json={"name": "Ops"})
            assert caught.value.code == "READ_ONLY"
        finally:
            client.close()

    @pytest.mark.parametrize(
        ("body", "headers"),
        [
            ({"items": [{"id": 1}, {"id": 2}, {"id": 3}]}, {"x-total-count": "7"}),
            ({"items": [{"id": 1}], "total_count": 9}, None),
        ],
        ids=["header-total", "body-total"],
    )
    def test_list_page_envelopes(self, body: Any, headers: dict[str, str] | None) -> None:
        from dispatch_client.testing import FakeTransport, make_response

        client = make_client(transport=FakeTransport([make_response(200, body, headers=headers)]))
        try:
            page = client.list_page("GET", "/workspaces", page=1, limit=2)
        finally:
            client.close()
        assert page["items"] == body["items"][:2]
        assert page["returned_count"] == min(len(body["items"]), 2)
        assert page["has_more"] is (len(body["items"]) > 2)
        expected_total = 7 if headers else body.get("total_count")
        assert page["total_count"] == expected_total
        assert page["query_id"]

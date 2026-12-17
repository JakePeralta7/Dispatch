"""The MCP operation table: ids, route resolution and registry extension."""

from __future__ import annotations

import pytest

from dispatch_mcp import operations
from dispatch_mcp.client import dispatch_client_available
from dispatch_mcp.operations import ROUTES, Operations, match_path, render_path, resolve


def _sample(route: operations.Route) -> dict[str, str]:
    return {name: f"v-{name}" for name in route.path_params}


class TestRouteTable:
    def test_operation_ids_are_unique(self):
        ids = [route.operation_id for route in ROUTES]
        assert len(ids) == len(set(ids))

    def test_routes_are_unique(self):
        routes = [(route.method, route.path) for route in ROUTES]
        assert len(routes) == len(set(routes))

    @pytest.mark.parametrize("route", ROUTES, ids=lambda route: route.operation_id)
    def test_every_route_resolves_by_its_own_template(self, route):
        path = render_path(route.path, _sample(route))
        resolved = resolve(route.method, path)
        assert resolved is not None
        assert resolved.operation_id == route.operation_id
        assert resolved.path_params == _sample(route)

    def test_paths_are_relative_to_api_v1(self):
        for route in ROUTES:
            assert route.path.startswith("/")
            assert not route.path.startswith("/api/")

    def test_render_path_quotes_parameter_values(self):
        assert (
            render_path("/projects/{project_id}/tasks/key/{key}", {"project_id": 11, "key": "A B"})
            == "/projects/11/tasks/key/A%20B"
        )

    def test_resolve_unquotes_captured_values(self):
        resolved = resolve("GET", "/projects/11/tasks/key/A%20B")
        assert resolved is not None
        assert resolved.path_params == {"project_id": "11", "key": "A B"}

    def test_match_path_rejects_wrong_shape(self):
        assert match_path("/workspaces/{workspace_id}", "/workspaces") is None
        assert match_path("/workspaces/{workspace_id}", "/workspaces/1/members") is None
        assert match_path("/workspaces", "/projects") is None

    def test_resolve_unknown_route_is_none(self):
        assert resolve("GET", "/not-a-dispatch-route") is None

    def test_operations_constant_matches_the_route(self):
        assert operations.route(Operations.TASKS_GET).path == "/tasks/{task_id}"
        assert operations.route(Operations.WORKSPACES_LIST).method == "GET"


@pytest.mark.skipif(not dispatch_client_available(), reason="dispatch-client is not installed")
class TestRegistryExtension:
    def test_registry_is_valid_and_contains_every_route(self):
        registry = operations.build_registry()
        registry.validate()
        ids = set(registry.ids())
        assert {route.operation_id for route in ROUTES} <= ids

    def test_default_table_ids_are_reused(self):
        from dispatch_client import default_registry

        defaults = default_registry()
        for operation in defaults:
            resolved = resolve(operation.method, operation.path)
            if resolved is not None:
                assert resolved.operation_id == operation.id

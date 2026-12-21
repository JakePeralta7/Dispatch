"""Goal/OKR, portfolio and strategy-map tools: paths, writes and gates."""

from __future__ import annotations

import pytest

from dispatch_mcp.helpers._shared import write
from dispatch_mcp.helpers.goals import (
    do_create_goal,
    do_create_portfolio,
    do_delete_goal,
    do_delete_portfolio,
    do_get_goal,
    do_get_portfolio,
    do_get_strategy_map,
    do_list_goals,
    do_list_portfolios,
    do_unlink_goal_project,
    do_unlink_goal_task,
    do_unlink_portfolio_project,
    do_update_goal,
    do_update_portfolio,
)
from dispatch_mcp.runtime import DispatchMcpError
from tests.fakes import FakeClient, make_response

GOAL = {
    "id": 3,
    "workspace_id": 7,
    "title": "Retention",
    "kind": "objective",
    "status": "on_track",
    "progress_mode": "manual",
    "progress": 40,
    "version": 2,
    "owner_id": 1,
    "updated_at": "2026-01-01T00:00:00Z",
    "linked_project_count": 1,
    "linked_task_count": 1,
    "linked_projects": [{"id": 11, "name": "Ops", "key_prefix": "OPS"}],
    "linked_tasks": [{"id": 5, "key": "OPS-5", "title": "Ship"}],
}
GOALS = [GOAL, {**GOAL, "id": 4, "title": "NRR"}]
PORTFOLIO = {
    "id": 4,
    "workspace_id": 7,
    "name": "Core",
    "owner_id": 1,
    "health": "on_track",
    "project_count": 1,
    "version": 1,
    "updated_at": "2026-01-01T00:00:00Z",
    "projects": [{"id": 11, "name": "Ops"}],
}
PORTFOLIOS = [PORTFOLIO, {**PORTFOLIO, "id": 5, "name": "Growth"}]


class TestGoalReads:
    def test_list_slices_and_forwards_filters(self):
        client = FakeClient([make_response({"items": GOALS})])
        result = do_list_goals(
            client,
            7,
            kind="objective",
            status="on_track",
            owner_id=1,
            parent_goal_id=3,
            page=2,
            limit=1,
        )
        assert result["items"] == [GOALS[1]]
        assert result["total_count"] == 2
        call = client.calls[0]
        assert (call.method, call.path) == ("GET", "/workspaces/7/goals")
        assert call.params == {
            "kind": "objective",
            "status": "on_track",
            "owner_id": 1,
            "parent_goal_id": 3,
        }

    def test_get_goal_and_strategy_map(self):
        client = FakeClient(
            [
                make_response(GOAL),
                make_response({"workspace_id": 7, "goals": [], "portfolios": []}),
            ]
        )
        assert do_get_goal(client, 3)["id"] == 3
        assert do_get_strategy_map(client, 7)["workspace_id"] == 7
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/goals/3"),
            ("GET", "/workspaces/7/strategy-map"),
        ]

    def test_list_and_get_portfolio(self):
        client = FakeClient([make_response({"items": PORTFOLIOS}), make_response(PORTFOLIO)])
        assert do_list_portfolios(client, 7, page=1, limit=1)["items"] == [PORTFOLIOS[0]]
        assert do_get_portfolio(client, 4)["id"] == 4
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/workspaces/7/portfolios"),
            ("GET", "/portfolios/4"),
        ]


class TestGoalWrites:
    def test_create_posts_defaults_and_optional_links(self):
        client = FakeClient([make_response({**GOAL, "id": 9})])
        do_create_goal(
            client,
            7,
            "Retention",
            kind="key_result",
            parent_goal_id=3,
            progress_mode="tasks",
            project_ids=[11],
            task_ids=[5],
        )
        call = client.calls[0]
        assert (call.method, call.path) == ("POST", "/workspaces/7/goals")
        assert call.json == {
            "title": "Retention",
            "kind": "key_result",
            "parent_goal_id": 3,
            "status": "not_started",
            "progress_mode": "tasks",
            "progress": 0,
            "project_ids": [11],
            "task_ids": [5],
        }

    def test_create_goal_is_idempotent_with_key(self):
        client = FakeClient([make_response(GOAL), make_response({**GOAL, "id": 99})])
        first = do_create_goal(client, 7, "Retention", idempotency_key="k1")
        second = do_create_goal(client, 7, "Retention", idempotency_key="k1")
        assert {k: v for k, v in second.items() if k != "idempotency_replayed"} == first
        assert second["idempotency_replayed"] is True
        assert len(client.calls) == 1

    def test_update_patches_only_given_fields_and_version(self):
        client = FakeClient([make_response({**GOAL, "version": 3})])
        do_update_goal(client, 3, title="Renamed", status="at_risk", version=2)
        call = client.calls[0]
        assert (call.method, call.path) == ("PATCH", "/goals/3")
        assert call.json == {"title": "Renamed", "status": "at_risk", "version": 2}

    def test_update_clears_description_and_parent_on_objective_transition(self):
        client = FakeClient(
            [
                make_response(
                    {
                        **GOAL,
                        "kind": "objective",
                        "description": None,
                        "parent_goal_id": None,
                        "version": 3,
                    }
                )
            ]
        )
        do_update_goal(client, 3, clear_description=True, kind="objective", version=2)
        call = client.calls[0]
        assert call.json == {
            "kind": "objective",
            "description": None,
            "parent_goal_id": None,
            "version": 2,
        }

    def test_update_rejects_conflicting_clear_flags(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_goal(client, 3, description="x", clear_description=True)
        assert caught.value.code == "INVALID_INPUT"
        with pytest.raises(DispatchMcpError) as caught_parent:
            do_update_goal(client, 3, kind="objective", parent_goal_id=1)
        assert caught_parent.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_update_rejects_a_no_op(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_goal(client, 3)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_update_checks_expected_updated_at(self):
        client = FakeClient([make_response(GOAL), make_response({**GOAL, "title": "New"})])
        do_update_goal(client, 3, title="New", expected_updated_at="2026-01-01T00:00:00Z")
        assert [(call.method, call.path) for call in client.calls] == [
            ("GET", "/goals/3"),
            ("PATCH", "/goals/3"),
        ]

    def test_delete_requires_confirm_and_dry_run_previews(self):
        client = FakeClient([make_response(GOAL)])
        preview = do_delete_goal(client, 3, dry_run=True)
        assert preview["dry_run"] is True
        plan = preview["plan"]
        assert plan["affected_count"] == 1
        assert plan["target"]["title"] == "Retention"
        assert plan["plan_token"]
        assert [(call.method, call.path) for call in client.calls] == [("GET", "/goals/3")]

        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_delete_goal(client, 3)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        assert client.calls == []
        do_delete_goal(client, 3, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == ("DELETE", "/goals/3")

    def test_goal_links_and_destructive_unlink_preview(self):
        client = FakeClient(
            [
                make_response({**GOAL, "version": 3}),
                make_response({**GOAL, "version": 4}),
                make_response(GOAL),
            ]
        )
        write(client, "PUT", "/goals/3/projects/11")
        write(client, "PUT", "/goals/3/tasks/5")
        dry = do_unlink_goal_task(client, 3, 5, dry_run=True)
        assert dry["dry_run"] is True
        assert dry["plan"]["target"]["linked_task"]["key"] == "OPS-5"
        assert dry["plan"]["affected_count"] == 1
        assert [(call.method, call.path) for call in client.calls] == [
            ("PUT", "/goals/3/projects/11"),
            ("PUT", "/goals/3/tasks/5"),
            ("GET", "/goals/3"),
        ]

        preview = do_unlink_goal_project(FakeClient([make_response(GOAL)]), 3, 11, dry_run=True)
        assert preview["plan"]["target"]["linked_project"]["key_prefix"] == "OPS"
        missing = do_unlink_goal_project(
            FakeClient([make_response({**GOAL, "linked_projects": []})]),
            3,
            11,
            dry_run=True,
        )
        assert missing["plan"]["affected_count"] == 0

        client = FakeClient([make_response(None, status=204)])
        with pytest.raises(DispatchMcpError) as caught:
            do_unlink_goal_project(client, 3, 11)
        assert caught.value.code == "CONFIRMATION_REQUIRED"
        do_unlink_goal_project(client, 3, 11, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/goals/3/projects/11",
        )


class TestPortfolioWrites:
    def test_create_update_delete_and_links(self):
        client = FakeClient(
            [
                make_response({**PORTFOLIO, "id": 9}),
                make_response({**PORTFOLIO, "name": "Core 2", "version": 2}),
                make_response(PORTFOLIO),
            ]
        )
        do_create_portfolio(client, 7, "Core", description="Top bets", project_ids=[11])
        assert (client.calls[0].method, client.calls[0].path) == (
            "POST",
            "/workspaces/7/portfolios",
        )
        assert client.calls[0].json == {
            "name": "Core",
            "description": "Top bets",
            "project_ids": [11],
        }
        do_update_portfolio(client, 4, name="Core 2", version=1)
        assert client.calls[1].json == {"name": "Core 2", "version": 1}
        preview = do_unlink_portfolio_project(
            FakeClient([make_response(PORTFOLIO)]), 4, 11, dry_run=True
        )
        assert preview["plan"]["target"]["linked_project"]["name"] == "Ops"

    def test_update_portfolio_clears_description(self):
        client = FakeClient([make_response({**PORTFOLIO, "description": None})])
        do_update_portfolio(client, 4, clear_description=True)
        assert client.calls[0].json == {"description": None}

    def test_update_portfolio_rejects_conflicting_clear(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_portfolio(client, 4, description="x", clear_description=True)
        assert caught.value.code == "INVALID_INPUT"
        assert client.calls == []

    def test_update_portfolio_rejects_no_op_and_delete_gate(self):
        client = FakeClient([])
        with pytest.raises(DispatchMcpError) as caught:
            do_update_portfolio(client, 4)
        assert caught.value.code == "INVALID_INPUT"

        client = FakeClient([make_response(PORTFOLIO)])
        preview = do_delete_portfolio(client, 4, dry_run=True)
        assert preview["plan"]["target"]["name"] == "Core"
        client = FakeClient([make_response(None, status=204)])
        do_delete_portfolio(client, 4, confirm=True)
        assert (client.calls[0].method, client.calls[0].path) == (
            "DELETE",
            "/portfolios/4",
        )

    def test_create_portfolio_idempotency(self):
        client = FakeClient([make_response(PORTFOLIO)])
        first = do_create_portfolio(client, 7, "Core", idempotency_key="p1")
        second = do_create_portfolio(client, 7, "Core", idempotency_key="p1")
        assert {k: v for k, v in second.items() if k != "idempotency_replayed"} == first
        assert second["idempotency_replayed"] is True
        assert len(client.calls) == 1

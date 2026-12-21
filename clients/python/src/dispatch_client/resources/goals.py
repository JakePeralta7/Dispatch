"""Goals, strategy map and portfolio resource wrappers."""

from __future__ import annotations

from collections.abc import Callable

from ..executor import OperationResult
from ..models import GoalCreate, GoalPatch, PortfolioCreate, PortfolioPatch

__all__ = ["GoalsResource", "PortfoliosResource"]


class GoalsResource:
    """Typed wrappers for the goals.* and strategy_map.* operations."""

    operation_ids: tuple[str, ...] = (
        "goals.list",
        "goals.create",
        "goals.get",
        "goals.update",
        "goals.delete",
        "goals.projects.link",
        "goals.projects.unlink",
        "goals.tasks.link",
        "goals.tasks.unlink",
        "strategy_map.get",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def list(
        self,
        workspace_id: int,
        *,
        kind: str | None = None,
        status: str | None = None,
        owner_id: int | None = None,
        parent_goal_id: int | None = None,
    ) -> OperationResult:
        """List workspace goals with optional kind/status/owner/parent filters."""
        query = {
            key: value
            for key, value in (
                ("kind", kind),
                ("status", status),
                ("owner_id", owner_id),
                ("parent_goal_id", parent_goal_id),
            )
            if value is not None
        }
        return self._execute(
            "goals.list",
            path_params={"workspace_id": workspace_id},
            query=query or None,
        )

    def create(self, workspace_id: int, body: GoalCreate) -> OperationResult:
        """Create a goal."""
        return self._execute("goals.create", path_params={"workspace_id": workspace_id}, body=body)

    def get(self, goal_id: int) -> OperationResult:
        """Get one goal."""
        return self._execute("goals.get", path_params={"goal_id": goal_id})

    def update(self, goal_id: int, body: GoalPatch) -> OperationResult:
        """Update a goal."""
        return self._execute("goals.update", path_params={"goal_id": goal_id}, body=body)

    def delete(self, goal_id: int) -> OperationResult:
        """Delete a goal (204)."""
        return self._execute("goals.delete", path_params={"goal_id": goal_id})

    def link_project(self, goal_id: int, project_id: int) -> OperationResult:
        """Link a project to a goal."""
        return self._execute(
            "goals.projects.link",
            path_params={"goal_id": goal_id, "project_id": project_id},
        )

    def unlink_project(self, goal_id: int, project_id: int) -> OperationResult:
        """Unlink a project from a goal (204)."""
        return self._execute(
            "goals.projects.unlink",
            path_params={"goal_id": goal_id, "project_id": project_id},
        )

    def link_task(self, goal_id: int, task_id: int) -> OperationResult:
        """Link a task to a goal."""
        return self._execute(
            "goals.tasks.link", path_params={"goal_id": goal_id, "task_id": task_id}
        )

    def unlink_task(self, goal_id: int, task_id: int) -> OperationResult:
        """Unlink a task from a goal (204)."""
        return self._execute(
            "goals.tasks.unlink",
            path_params={"goal_id": goal_id, "task_id": task_id},
        )

    def strategy_map(self, workspace_id: int) -> OperationResult:
        """Workspace strategy map."""
        return self._execute("strategy_map.get", path_params={"workspace_id": workspace_id})


class PortfoliosResource:
    """Typed wrappers for the portfolios.* operations."""

    operation_ids: tuple[str, ...] = (
        "portfolios.list",
        "portfolios.create",
        "portfolios.get",
        "portfolios.update",
        "portfolios.delete",
        "portfolios.projects.link",
        "portfolios.projects.unlink",
    )

    def __init__(self, execute: Callable[..., OperationResult]) -> None:
        self._execute = execute

    def list(self, workspace_id: int) -> OperationResult:
        """List workspace portfolios."""
        return self._execute("portfolios.list", path_params={"workspace_id": workspace_id})

    def create(self, workspace_id: int, body: PortfolioCreate) -> OperationResult:
        """Create a portfolio."""
        return self._execute(
            "portfolios.create", path_params={"workspace_id": workspace_id}, body=body
        )

    def get(self, portfolio_id: int) -> OperationResult:
        """Get one portfolio."""
        return self._execute("portfolios.get", path_params={"portfolio_id": portfolio_id})

    def update(self, portfolio_id: int, body: PortfolioPatch) -> OperationResult:
        """Update a portfolio."""
        return self._execute(
            "portfolios.update",
            path_params={"portfolio_id": portfolio_id},
            body=body,
        )

    def delete(self, portfolio_id: int) -> OperationResult:
        """Delete a portfolio (204)."""
        return self._execute("portfolios.delete", path_params={"portfolio_id": portfolio_id})

    def link_project(self, portfolio_id: int, project_id: int) -> OperationResult:
        """Link a project to a portfolio."""
        return self._execute(
            "portfolios.projects.link",
            path_params={"portfolio_id": portfolio_id, "project_id": project_id},
        )

    def unlink_project(self, portfolio_id: int, project_id: int) -> OperationResult:
        """Unlink a project from a portfolio (204)."""
        return self._execute(
            "portfolios.projects.unlink",
            path_params={"portfolio_id": portfolio_id, "project_id": project_id},
        )

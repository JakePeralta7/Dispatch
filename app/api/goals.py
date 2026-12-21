"""Goal/OKR, portfolio and strategy-map HTTP routes (E22).

Thin adapters over app.services.goals: request validation, parameter bounds
and response models. All authorization, visibility-scoped rollups, version
checks and link caps live in the service.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Response

from app.api.deps import Caller, DbSession
from app.schemas.common import Items
from app.schemas.goals import (
    GoalCreate,
    GoalPatch,
    GoalRead,
    GoalSummaryRead,
    PortfolioCreate,
    PortfolioDetailRead,
    PortfolioPatch,
    PortfolioRead,
    StrategyMapRead,
)
from app.services import goals as goal_service
from app.vocabularies import GoalKind, GoalStatus

router = APIRouter(tags=["goals"])


# --- goals ---------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/goals", response_model=Items[GoalSummaryRead])
async def list_goals(
    workspace_id: int,
    db: DbSession,
    current: Caller,
    kind: GoalKind | None = Query(default=None),
    status: GoalStatus | None = Query(default=None),
    owner_id: int | None = Query(default=None, ge=1),
    parent_goal_id: int | None = Query(default=None, ge=1),
) -> Items[GoalSummaryRead]:
    """List workspace goals (optional kind/status/owner/parent filters)."""
    return await goal_service.list_goals(
        db,
        current.user,
        workspace_id,
        kind=kind,
        status=status,
        owner_id=owner_id,
        parent_goal_id=parent_goal_id,
    )


@router.post("/workspaces/{workspace_id}/goals", response_model=GoalRead, status_code=201)
async def create_goal(
    workspace_id: int,
    payload: GoalCreate,
    db: DbSession,
    current: Caller,
) -> GoalRead:
    """Create an objective or key result (workspace member+)."""
    return await goal_service.create_goal(db, current.user, workspace_id, payload)


@router.get("/goals/{goal_id}", response_model=GoalRead)
async def get_goal(goal_id: int, db: DbSession, current: Caller) -> GoalRead:
    """One goal with its visibility-scoped linked projects and tasks."""
    return await goal_service.get_goal(db, current.user, goal_id)


@router.patch("/goals/{goal_id}", response_model=GoalRead)
async def update_goal(goal_id: int, payload: GoalPatch, db: DbSession, current: Caller) -> GoalRead:
    """Patch a goal; a stale version is a 409."""
    return await goal_service.update_goal(db, current.user, goal_id, payload)


@router.delete("/goals/{goal_id}", status_code=204)
async def delete_goal(goal_id: int, db: DbSession, current: Caller) -> Response:
    """Delete a goal and its links (owner or workspace admin+)."""
    await goal_service.delete_goal(db, current.user, goal_id)
    return Response(status_code=204)


@router.put("/goals/{goal_id}/projects/{project_id}", response_model=GoalRead)
async def link_goal_project(
    goal_id: int, project_id: int, db: DbSession, current: Caller
) -> GoalRead:
    """Link a visible project (idempotent; bumps the goal version)."""
    return await goal_service.link_goal_project(db, current.user, goal_id, project_id)


@router.delete("/goals/{goal_id}/projects/{project_id}", status_code=204)
async def unlink_goal_project(
    goal_id: int, project_id: int, db: DbSession, current: Caller
) -> Response:
    """Unlink a visible project from a goal (idempotent)."""
    await goal_service.unlink_goal_project(db, current.user, goal_id, project_id)
    return Response(status_code=204)


@router.put("/goals/{goal_id}/tasks/{task_id}", response_model=GoalRead)
async def link_goal_task(goal_id: int, task_id: int, db: DbSession, current: Caller) -> GoalRead:
    """Link a visible task (idempotent; bumps the goal version)."""
    return await goal_service.link_goal_task(db, current.user, goal_id, task_id)


@router.delete("/goals/{goal_id}/tasks/{task_id}", status_code=204)
async def unlink_goal_task(goal_id: int, task_id: int, db: DbSession, current: Caller) -> Response:
    """Unlink a visible task from a goal (idempotent)."""
    await goal_service.unlink_goal_task(db, current.user, goal_id, task_id)
    return Response(status_code=204)


# --- strategy map --------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/strategy-map", response_model=StrategyMapRead)
async def get_strategy_map(workspace_id: int, db: DbSession, current: Caller) -> StrategyMapRead:
    """Goals plus portfolio health for the workspace strategy map."""
    return await goal_service.strategy_map(db, current.user, workspace_id)


# --- portfolios ----------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/portfolios", response_model=Items[PortfolioRead])
async def list_portfolios(
    workspace_id: int, db: DbSession, current: Caller
) -> Items[PortfolioRead]:
    """List portfolios of a workspace with health rollups."""
    return await goal_service.list_portfolios(db, current.user, workspace_id)


@router.post(
    "/workspaces/{workspace_id}/portfolios",
    response_model=PortfolioDetailRead,
    status_code=201,
)
async def create_portfolio(
    workspace_id: int,
    payload: PortfolioCreate,
    db: DbSession,
    current: Caller,
) -> PortfolioDetailRead:
    """Create a portfolio of visible projects (workspace member+)."""
    return await goal_service.create_portfolio(db, current.user, workspace_id, payload)


@router.get("/portfolios/{portfolio_id}", response_model=PortfolioDetailRead)
async def get_portfolio(portfolio_id: int, db: DbSession, current: Caller) -> PortfolioDetailRead:
    """One portfolio with its visibility-scoped project health rows."""
    return await goal_service.get_portfolio(db, current.user, portfolio_id)


@router.patch("/portfolios/{portfolio_id}", response_model=PortfolioDetailRead)
async def update_portfolio(
    portfolio_id: int,
    payload: PortfolioPatch,
    db: DbSession,
    current: Caller,
) -> PortfolioDetailRead:
    """Patch a portfolio; a stale version is a 409."""
    return await goal_service.update_portfolio(db, current.user, portfolio_id, payload)


@router.delete("/portfolios/{portfolio_id}", status_code=204)
async def delete_portfolio(portfolio_id: int, db: DbSession, current: Caller) -> Response:
    """Delete a portfolio (owner or workspace admin+)."""
    await goal_service.delete_portfolio(db, current.user, portfolio_id)
    return Response(status_code=204)


@router.put(
    "/portfolios/{portfolio_id}/projects/{project_id}",
    response_model=PortfolioDetailRead,
)
async def link_portfolio_project(
    portfolio_id: int, project_id: int, db: DbSession, current: Caller
) -> PortfolioDetailRead:
    """Link a visible project (idempotent; bumps the portfolio version)."""
    return await goal_service.link_portfolio_project(db, current.user, portfolio_id, project_id)


@router.delete("/portfolios/{portfolio_id}/projects/{project_id}", status_code=204)
async def unlink_portfolio_project(
    portfolio_id: int, project_id: int, db: DbSession, current: Caller
) -> Response:
    """Unlink a visible project from a portfolio (idempotent)."""
    await goal_service.unlink_portfolio_project(db, current.user, portfolio_id, project_id)
    return Response(status_code=204)

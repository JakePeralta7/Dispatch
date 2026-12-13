"""Assemble the domain routers into the single ``/api/v1`` API router."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import boards, projects, statuses, tasks, workspaces

api_router = APIRouter()
api_router.include_router(workspaces.router)
api_router.include_router(projects.router)
api_router.include_router(statuses.router)
api_router.include_router(boards.router)
api_router.include_router(tasks.router)

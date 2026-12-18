"""Compatibility shim: slug rules moved to :mod:`app.services.slugs`.

Kept until the branch-owned consumers (`app/api/projects.py`,
`app/api/workspaces.py`, `tests/api_helpers.py`) import the service directly.
"""

from app.services.slugs import (
    project_slug_taken,
    slugify,
    unique_project_slug,
    unique_workspace_slug,
    workspace_slug_taken,
)

__all__ = [
    "project_slug_taken",
    "slugify",
    "unique_project_slug",
    "unique_workspace_slug",
    "workspace_slug_taken",
]

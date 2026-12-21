"""Shared schema primitives: literal aliases, string constraints, list envelope.

Create and patch bodies are separate models: patch handling applies
``model_dump(exclude_unset=True)`` so an omitted field is a no-op while an
explicit ``null`` clears a nullable one.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

from app.vocabularies import StatusCategory as StatusCategory

#: Workspace roles plus the project-only "commenter"; ``guest`` is a
#: workspace role and ``commenter`` a project role, and the services reject
#: each in the wrong scope.
Role = Literal["owner", "admin", "member", "commenter", "viewer", "guest"]


Name150 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]


Name100 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


Name50 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


Title500 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


PasswordValue = Annotated[str, StringConstraints(max_length=1024)]


SlugValue = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=150, pattern=r"^[a-z0-9-]+$"),
]


class Items[T](BaseModel):
    """List envelope; every Task 4 collection uses this stable shape."""

    items: list[T]

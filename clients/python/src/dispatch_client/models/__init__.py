"""Pydantic wire models for Dispatch's public API.

``_generated.py`` is produced from ``contracts/openapi-v1.json`` by
``scripts/generate_models.py``; never edit it by hand. ``tasks.py`` re-exports
the task models the registry and resources use.
"""

from ._generated import *  # noqa: F403
from .tasks import *  # noqa: F403

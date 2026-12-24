"""Codegen gate (Task 12): committed openapi.json matches a fresh export.

The full regenerate-and-diff gate (both generated files) runs in
``tools/verify.py`` / CI; this test pins the backend half inside pytest.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_committed_openapi_json_is_fresh() -> None:
    """contracts/openapi-v1.json must be byte-identical to a fresh app export."""
    from app.main import app

    rendered = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"
    stored = (ROOT / "contracts" / "openapi-v1.json").read_text(encoding="utf-8")
    assert stored == rendered

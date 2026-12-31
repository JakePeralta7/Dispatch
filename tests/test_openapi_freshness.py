"""Codegen gate (Task 12): committed openapi.json matches a fresh export.

The full regenerate-and-diff gate (both generated files) runs in
``tools/verify.py`` / CI; this test pins the backend half inside pytest.
Deterministic rendering and LF-normalized comparison come from the
exact-pinned ``quoin_devtools.openapi`` package, matching the export CLI.
"""

from __future__ import annotations

from pathlib import Path

from quoin_devtools.openapi import check_rendered, render_json

ROOT = Path(__file__).resolve().parents[1]


def test_committed_openapi_json_is_fresh() -> None:
    """contracts/openapi-v1.json must be byte-identical to a fresh app export."""
    from app.main import app

    rendered = render_json(app.openapi())
    assert check_rendered(ROOT / "contracts" / "openapi-v1.json", rendered)

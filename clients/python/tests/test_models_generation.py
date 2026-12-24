"""The generated wire models are deterministic and match the OpenAPI snapshot."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "scripts" / "generate_models.py"
COMMITTED = PROJECT / "src" / "dispatch_client" / "models" / "_generated.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_models", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_reads_the_committed_snapshot() -> None:
    module = _load_script()
    assert module.ROOT == PROJECT.parents[1]
    assert module.OPENAPI_PATH == module.ROOT / "contracts" / "openapi-v1.json"
    assert module.OPENAPI_PATH.is_file()


def test_generated_models_are_deterministic_and_current(tmp_path: Path) -> None:
    module = _load_script()
    first = tmp_path / "first.py"
    second = tmp_path / "second.py"
    module.render(first)
    module.render(second)

    first_text = first.read_bytes()
    assert first_text == second.read_bytes(), "model generation is not deterministic"
    assert first_text == COMMITTED.read_bytes(), (
        "models/_generated.py is stale; run `uv run python scripts/generate_models.py`"
    )

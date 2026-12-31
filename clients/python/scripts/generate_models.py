"""Generate the Dispatch wire models from the committed OpenAPI snapshot.

Reads ``contracts/openapi-v1.json`` from the Dispatch repository root and writes
``src/dispatch_client/models/_generated.py`` with the pinned
``datamodel-code-generator``. Command construction, deterministic isolated ruff
formatting and freshness checks come from the exact-pinned
``quoin_devtools.client`` package; Dispatch keeps its repo-anchored paths and
generator configuration. Requires the project's dev dependencies
(``datamodel-code-generator``, ``ruff`` and ``quoin-devtools``).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from quoin_devtools.client import CodegenConfig, codegen_main, render_generated

ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = ROOT / "contracts" / "openapi-v1.json"
PROJECT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = PROJECT_DIR / "src" / "dispatch_client" / "models" / "_generated.py"

CODEGEN_CONFIG = CodegenConfig(
    root=ROOT,
    input_path=OPENAPI_PATH,
    output_path=DEFAULT_OUTPUT,
)


def render(output: Path = DEFAULT_OUTPUT) -> None:
    """Regenerate ``output`` from the committed OpenAPI snapshot."""
    render_generated(CODEGEN_CONFIG, output)


def main(argv: Sequence[str] | None = None) -> int:
    """Generate the wire models or verify the committed file with ``--check``."""
    return codegen_main(CODEGEN_CONFIG, argv)


if __name__ == "__main__":
    raise SystemExit(main())

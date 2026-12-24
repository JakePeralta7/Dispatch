"""Generate the Dispatch wire models from the committed OpenAPI snapshot.

Reads ``contracts/openapi-v1.json`` from the Dispatch repository root and writes
``src/dispatch_client/models/_generated.py`` with the pinned
``datamodel-code-generator``. The output is deterministic (no timestamp header,
explicit isolated ruff formatting), so regenerating and diffing is a meaningful
check. Requires the project's dev dependencies (``datamodel-code-generator``
and ``ruff``).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = ROOT / "contracts" / "openapi-v1.json"
PROJECT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = PROJECT_DIR / "src" / "dispatch_client" / "models" / "_generated.py"

GENERATOR_OPTIONS = (
    "--input-file-type",
    "openapi",
    "--output-model-type",
    "pydantic_v2.BaseModel",
    "--target-python-version",
    "3.14",
    "--use-standard-collections",
    "--use-union-operator",
    "--use-annotated",
    "--field-constraints",
    "--use-default",
    "--deserialize-default-values",
    "enum",
    "--disable-timestamp",
    "--no-formatters",
)

RUFF_LINE_LENGTH = "100"
RUFF_SELECT = "E,W,F,I,UP,B,C4"


def build_command(output: Path) -> list[str]:
    """The exact generator command, independent of where it is run from."""
    return [
        sys.executable,
        "-m",
        "datamodel_code_generator",
        "--input",
        OPENAPI_PATH.relative_to(ROOT).as_posix(),
        *GENERATOR_OPTIONS,
        "--output",
        str(output),
    ]


def render(output: Path) -> None:
    """Regenerate ``output`` from the OpenAPI snapshot.

    Formatting and lint fixes run with an explicit, isolated ruff
    configuration so the result does not depend on where ``output`` lives.
    """
    if not OPENAPI_PATH.is_file():
        raise FileNotFoundError(f"OpenAPI snapshot not found: {OPENAPI_PATH}")
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(build_command(output), cwd=ROOT, check=True)
    _ruff("format", "--isolated", "--line-length", RUFF_LINE_LENGTH, str(output))
    _ruff(
        "check",
        "--isolated",
        "--fix",
        "--line-length",
        RUFF_LINE_LENGTH,
        "--select",
        RUFF_SELECT,
        str(output),
    )
    _ruff("format", "--isolated", "--line-length", RUFF_LINE_LENGTH, str(output))


def _ruff(*args: str) -> None:
    subprocess.run([sys.executable, "-m", "ruff", *args], cwd=ROOT, check=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="destination file (default: src/dispatch_client/models/_generated.py)",
    )
    args = parser.parse_args(argv)
    render(args.output)
    print(f"generated {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

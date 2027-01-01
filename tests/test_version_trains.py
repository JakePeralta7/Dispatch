"""Version-train drift guard: CI, Dockerfile and pyproject must agree.

Textual assertions (modelled on Ampy3's CI drift guard): every
'python-version' in 'ci.yml' must match the Dockerfile Python
major.minor, every 'node-version' must match the Dockerfile Node major,
and the 'pyproject.toml' 'requires-python' floor must not be above the
CI Python. Aligning CI up to the Docker trains (D21) is only safe while
these stay in step; bumping one train without the others fails here.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI_PATH = ROOT / ".github" / "workflows" / "ci.yml"
DOCKERFILE_PATH = ROOT / "Dockerfile"
PYPROJECT_PATH = ROOT / "pyproject.toml"

_CI_PYTHON = re.compile(r'python-version:\s*"?(\d+)\.(\d+)"?')
_CI_NODE = re.compile(r'node-version:\s*"?(\d+)"?')
_DOCKER_PYTHON = re.compile(r"^FROM python:(\d+)\.(\d+)\.\d+-slim", re.MULTILINE)
_DOCKER_NODE = re.compile(r"^FROM node:(\d+)\.\d+\.\d+-slim", re.MULTILINE)


def _version_tuple(groups: tuple[str, ...]) -> tuple[int, ...]:
    return tuple(int(group) for group in groups)


def _docker_python_versions() -> set[tuple[int, ...]]:
    docker = DOCKERFILE_PATH.read_text(encoding="utf-8")
    versions = {_version_tuple(match.groups()) for match in _DOCKER_PYTHON.finditer(docker)}
    assert versions, "no FROM python:<major.minor.patch>-slim image in Dockerfile"
    return versions


def _docker_node_versions() -> set[tuple[int, ...]]:
    docker = DOCKERFILE_PATH.read_text(encoding="utf-8")
    versions = {_version_tuple(match.groups()) for match in _DOCKER_NODE.finditer(docker)}
    assert versions, "no FROM node:<major>.<minor>.<patch>-slim image in Dockerfile"
    return versions


def _ci_python_versions() -> set[tuple[int, ...]]:
    ci = CI_PATH.read_text(encoding="utf-8")
    versions = {_version_tuple(match.groups()) for match in _CI_PYTHON.finditer(ci)}
    assert versions, "no python-version in .github/workflows/ci.yml"
    return versions


def _ci_node_versions() -> set[tuple[int, ...]]:
    ci = CI_PATH.read_text(encoding="utf-8")
    versions = {_version_tuple(match.groups()) for match in _CI_NODE.finditer(ci)}
    assert versions, "no node-version in .github/workflows/ci.yml"
    return versions


def _project_dependency_names() -> set[str]:
    pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    names: set[str] = set()
    for dependency in pyproject["project"].get("dependencies", []):
        name = re.split(r"[\[<>=!~;\s]", str(dependency), maxsplit=1)[0]
        names.add(re.sub(r"[-_.]+", "-", name).lower())
    return names


def _requires_python_floor() -> tuple[int, ...]:
    pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    requires = str(pyproject["project"]["requires-python"])
    match = re.search(r">=(\d+(?:\.\d+)*)", requires)
    assert match is not None, "requires-python has no >= floor: " + repr(requires)
    return _version_tuple(tuple(match.group(1).split(".")))


def test_httpx_is_a_runtime_dependency() -> None:
    names = _project_dependency_names()
    assert "httpx" in names, (
        "httpx must be a [project] runtime dependency (OIDC provider calls "
        "need it in shipped --no-dev images), got: " + repr(sorted(names))
    )


def test_ci_python_version_matches_dockerfile_python() -> None:
    docker_versions = _docker_python_versions()
    assert len(docker_versions) == 1, "Dockerfile Python trains drifted: " + repr(docker_versions)
    ci_versions = _ci_python_versions()
    assert ci_versions == docker_versions, (
        "CI python-version " + repr(ci_versions) + " != Dockerfile python " + repr(docker_versions)
    )


def test_ci_node_version_matches_dockerfile_node() -> None:
    docker_versions = _docker_node_versions()
    assert len(docker_versions) == 1, "Dockerfile Node trains drifted: " + repr(docker_versions)
    docker_major = next(iter(docker_versions))[:1]
    ci_versions = _ci_node_versions()
    assert ci_versions == {docker_major}, (
        "CI node-version " + repr(ci_versions) + " != Dockerfile node major " + repr(docker_major)
    )


def test_pyproject_requires_python_floor_not_above_ci_python() -> None:
    ci_versions = _ci_python_versions()
    assert len(ci_versions) == 1, "CI Python versions drifted: " + repr(ci_versions)
    ci_python = next(iter(ci_versions))
    floor = _requires_python_floor()
    # Pad the shorter tuple so (3, 14) <= (3, 15) and (3, 15, 0) <= (3, 15) hold.
    width = max(len(floor), len(ci_python))
    floor_padded = floor + (0,) * (width - len(floor))
    ci_padded = ci_python + (0,) * (width - len(ci_python))
    assert floor_padded <= ci_padded, (
        "requires-python floor " + repr(floor) + " is above CI Python " + repr(ci_python)
    )


DOC_PATH = ROOT / "docs" / "toolchain.md"
COMPOSE_PATH = ROOT / "compose.yaml"
WEB_PACKAGE_PATH = ROOT / "web" / "package.json"

_CI_JOB = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")
_CI_ACTION = re.compile(r"uses:\s*(\S+)@([0-9a-f]{40})\s*#\s*v([\d.]+)")
_CI_PNPM = re.compile(
    r"uses:\s*pnpm/action-setup@[0-9a-f]{40}[^\n]*\n\s+with:\s*\n\s+version:\s*(\S+)"
)
_POSTGRES_IMAGE = re.compile(r"image:\s*(postgres:\S+)")
_PINNED_POSTGRES_IMAGE = re.compile(r"postgres:(\d+)-alpine@sha256:[0-9a-f]{64}")
_DOCKER_PG_CLIENT = re.compile(r"postgresql-client-(\d+)\b")
_DOCKER_UV = re.compile(r"ghcr\.io/astral-sh/uv:(\d+\.\d+\.\d+)@sha256:[0-9a-f]{64}")
_PACKAGE_MANAGER = re.compile(r"pnpm@(\S+)")


def _document_rows(section: str) -> dict[str, str]:
    """Parse the first GFM table under a '## <section>' heading into {column 1: column 2}."""
    assert DOC_PATH.is_file(), "docs/toolchain.md is missing"
    text = DOC_PATH.read_text(encoding="utf-8")
    heading = re.search(r"^##\s+" + re.escape(section) + r"\s*$", text, re.MULTILINE)
    assert heading is not None, f"docs/toolchain.md has no '## {section}' heading"
    table: list[str] = []
    for line in text[heading.end() :].splitlines():
        if line.lstrip().startswith("|"):
            table.append(line.strip())
        elif table:
            break
    rows: dict[str, str] = {}
    for line in table[2:]:
        cells = [cell.strip().strip("`") for cell in line.strip("|").split("|")]
        if len(cells) >= 2 and cells[0]:
            rows[cells[0]] = cells[1]
    return rows


def _ci_jobs() -> dict[str, str]:
    """Split ci.yml into job blocks keyed by the two-space-indented job names."""
    jobs: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    in_jobs = False
    for line in CI_PATH.read_text(encoding="utf-8").splitlines():
        if not in_jobs:
            if line.strip() == "jobs:":
                in_jobs = True
            continue
        match = _CI_JOB.match(line)
        if match:
            if current is not None:
                jobs[current] = "\n".join(lines)
            current = match.group(1)
            lines = []
        elif line and not line.startswith(" "):
            break
        elif current is not None:
            lines.append(line)
    if current is not None:
        jobs[current] = "\n".join(lines)
    return jobs


def _action_pins(action: str) -> dict[str, tuple[str, str]]:
    """Map each CI job to the (sha, version) of its '<action>@<sha> # v<version>' pin."""
    pins: dict[str, tuple[str, str]] = {}
    for job, block in _ci_jobs().items():
        for match in _CI_ACTION.finditer(block):
            if match.group(1) == action:
                pins[job] = (match.group(2), match.group(3))
    return pins


def _single(values: set[tuple[int, ...]], what: str) -> tuple[int, ...]:
    assert len(values) == 1, f"{what} drifted: {sorted(values)!r}"
    return next(iter(values))


def _postgres_images(path: Path) -> list[str]:
    return _POSTGRES_IMAGE.findall(path.read_text(encoding="utf-8"))


def _ci_pnpm_version() -> str:
    matches = _CI_PNPM.findall(CI_PATH.read_text(encoding="utf-8"))
    assert len(matches) == 1, (
        f".github/workflows/ci.yml: expected one pnpm/action-setup version, found {matches!r}"
    )
    return matches[0]


def _package_json_pnpm_version() -> str:
    package = json.loads(WEB_PACKAGE_PATH.read_text(encoding="utf-8"))
    package_manager = str(package.get("packageManager", ""))
    match = _PACKAGE_MANAGER.fullmatch(package_manager)
    assert match is not None, (
        f"web/package.json: packageManager is not pnpm@<version>: {package_manager!r}"
    )
    return match.group(1)


def _ruff_target() -> str:
    pyproject = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    return str(pyproject["tool"]["ruff"]["target-version"])


def _docker_uv_version() -> str:
    versions = set(_DOCKER_UV.findall(DOCKERFILE_PATH.read_text(encoding="utf-8")))
    assert versions, "Dockerfile: no ghcr.io/astral-sh/uv:<version>@sha256:<digest> image"
    assert len(versions) == 1, f"Dockerfile uv image versions drifted: {sorted(versions)!r}"
    return versions.pop()


def _canonical_action_pin(action: str) -> str:
    counts = Counter(f"v{version}@{sha}" for sha, version in _action_pins(action).values())
    assert counts, f".github/workflows/ci.yml: no pin for {action}"
    ranked = counts.most_common()
    if len(ranked) > 1:
        assert ranked[0][1] > ranked[1][1], (
            f".github/workflows/ci.yml: {action} pins tie: {dict(counts)!r}"
        )
    return ranked[0][0]


def _repository_baseline() -> dict[str, str]:
    ci_python = _single(_ci_python_versions(), "CI python-version in .github/workflows/ci.yml")
    docker_python = _single(_docker_python_versions(), "Dockerfile python image")
    assert docker_python[:2] == ci_python, (
        f"Dockerfile python {docker_python!r} != CI python {ci_python!r}"
    )
    ci_node = _single(_ci_node_versions(), "CI node-version in .github/workflows/ci.yml")
    docker_node = _single(_docker_node_versions(), "Dockerfile node image")
    assert docker_node[:1] == ci_node, f"Dockerfile node {docker_node!r} != CI node {ci_node!r}"
    ci_postgres = _postgres_images(CI_PATH)
    compose_postgres = _postgres_images(COMPOSE_PATH)
    assert len(ci_postgres) == 1, (
        f".github/workflows/ci.yml: expected one Postgres image, found {ci_postgres!r}"
    )
    assert ci_postgres == compose_postgres, (
        f"compose.yaml Postgres image {compose_postgres!r} != "
        f".github/workflows/ci.yml {ci_postgres!r}"
    )
    ci_pnpm = _ci_pnpm_version()
    package_pnpm = _package_json_pnpm_version()
    assert ci_pnpm == package_pnpm, (
        f"web/package.json packageManager pnpm {package_pnpm!r} != "
        f".github/workflows/ci.yml pnpm/action-setup {ci_pnpm!r}"
    )
    return {
        "Python runtime": ".".join(str(part) for part in ci_python),
        "Python floor": ">=" + ".".join(str(part) for part in _requires_python_floor()),
        "Node runtime": str(ci_node[0]),
        "pnpm": ci_pnpm,
        "PostgreSQL image": ci_postgres[0],
        "setup-uv action": _canonical_action_pin("astral-sh/setup-uv"),
        "setup-node action": _canonical_action_pin("actions/setup-node"),
        "setup-java action": _canonical_action_pin("actions/setup-java"),
        "setup-android action": _canonical_action_pin("android-actions/setup-android"),
        "setup-gradle action": _canonical_action_pin("gradle/actions/setup-gradle"),
        "uv image (Dockerfile)": _docker_uv_version(),
        "ruff target": _ruff_target(),
    }


def test_documented_toolchain_matches_repository() -> None:
    documented = _document_rows("Baseline")
    discovered = _repository_baseline()
    missing = sorted(set(discovered) - set(documented))
    stale = sorted(set(documented) - set(discovered))
    assert not missing and not stale, (
        f"docs/toolchain.md baseline rows differ from the repository: "
        f"missing={missing!r} stale={stale!r}"
    )
    for tool, expected in discovered.items():
        assert documented[tool] == expected, (
            f"docs/toolchain.md: {tool} records {documented[tool]!r} "
            f"but the repository has {expected!r}"
        )


def test_setup_uv_action_pin_is_canonical_plus_exact_debt() -> None:
    baseline = _document_rows("Baseline")
    assert "setup-uv action" in baseline, "docs/toolchain.md: no 'setup-uv action' baseline row"
    canonical = baseline["setup-uv action"]
    exceptions = _document_rows("Exceptions")
    pins = _action_pins("astral-sh/setup-uv")
    assert len(pins) == 4, (
        f".github/workflows/ci.yml: expected 4 setup-uv pins, found {len(pins)}: {pins!r}"
    )
    for job, (sha, version) in sorted(pins.items()):
        actual = f"v{version}@{sha}"
        expected = exceptions.get(job, canonical)
        assert actual == expected, (
            f".github/workflows/ci.yml: job {job} uses setup-uv {actual} "
            f"but docs/toolchain.md expects {expected}"
        )
    stale = sorted(set(exceptions) - set(pins))
    assert not stale, f"docs/toolchain.md: setup-uv exception rows for absent jobs: {stale!r}"
    debt = sorted(job for job in pins if job in exceptions)
    assert not debt, f"docs/toolchain.md: unexpected setup-uv debt {debt!r}"


def test_postgres_image_matches_compose_and_documentation() -> None:
    documented = _document_rows("Baseline")["PostgreSQL image"]
    ci_images = _postgres_images(CI_PATH)
    compose_images = _postgres_images(COMPOSE_PATH)
    assert len(ci_images) == 1, (
        f".github/workflows/ci.yml: expected one Postgres image, found {ci_images!r}"
    )
    assert len(compose_images) == 1, (
        f"compose.yaml: expected one Postgres image, found {compose_images!r}"
    )
    assert ci_images == compose_images, (
        f"compose.yaml Postgres image {compose_images!r} != .github/workflows/ci.yml {ci_images!r}"
    )
    assert ci_images[0] == documented, (
        f"docs/toolchain.md: PostgreSQL image records {documented} "
        f"but ci.yml/compose.yaml use {ci_images[0]}"
    )


def test_dockerfile_postgres_client_major_matches_server_image() -> None:
    ci_images = _postgres_images(CI_PATH)
    assert len(ci_images) == 1, (
        f".github/workflows/ci.yml: expected one Postgres image, found {ci_images!r}"
    )
    image = _PINNED_POSTGRES_IMAGE.fullmatch(ci_images[0])
    assert image is not None, (
        "PostgreSQL image must be digest-pinned postgres:<major>-alpine: " + repr(ci_images[0])
    )
    server_major = image.group(1)
    clients = _DOCKER_PG_CLIENT.findall(DOCKERFILE_PATH.read_text(encoding="utf-8"))
    assert clients, "Dockerfile: no postgresql-client-<major> package installed"
    assert set(clients) == {server_major}, (
        f"Dockerfile PostgreSQL client major {clients!r} != server image major {server_major!r}"
    )


def test_ci_postgres_client_major_matches_server_image() -> None:
    ci_images = _postgres_images(CI_PATH)
    assert len(ci_images) == 1, (
        f".github/workflows/ci.yml: expected one Postgres image, found {ci_images!r}"
    )
    image = _PINNED_POSTGRES_IMAGE.fullmatch(ci_images[0])
    assert image is not None, (
        "PostgreSQL image must be digest-pinned postgres:<major>-alpine: " + repr(ci_images[0])
    )
    server_major = image.group(1)
    ci_text = CI_PATH.read_text(encoding="utf-8")
    clients = _DOCKER_PG_CLIENT.findall(ci_text)
    assert clients, "ci.yml: no postgresql-client-<major> package installed"
    assert set(clients) == {server_major}, (
        f"ci.yml PostgreSQL client major {clients!r} != server image major {server_major!r}"
    )
    # The unversioned pg_dump on PATH is pg_wrapper on Ubuntu and can select
    # an older preinstalled client; CI must invoke the versioned binaries and
    # prepend that directory to PATH for the test step.
    versioned_bin = f"/usr/lib/postgresql/{server_major}/bin"
    assert f"pg_bin={versioned_bin}" in ci_text
    assert 'echo "$pg_bin" >> "$GITHUB_PATH"' in ci_text


def test_compose_mounts_versioned_postgres_parent_directory() -> None:
    compose = COMPOSE_PATH.read_text(encoding="utf-8")
    assert re.search(r"^\s*-\s*pgdata:/var/lib/postgresql\s*$", compose, re.MULTILINE), (
        "compose.yaml: pgdata must mount /var/lib/postgresql so Postgres 19 keeps "
        "its versioned data directory inside the named volume"
    )
    assert "/var/lib/postgresql/data" not in compose


def test_pnpm_version_matches_package_json_and_documentation() -> None:
    documented = _document_rows("Baseline")["pnpm"]
    ci_version = _ci_pnpm_version()
    package_version = _package_json_pnpm_version()
    assert ci_version == package_version, (
        f"web/package.json packageManager pnpm {package_version} != "
        f".github/workflows/ci.yml pnpm/action-setup {ci_version}"
    )
    assert ci_version == documented, (
        f"docs/toolchain.md: pnpm records {documented} but the repository pins {ci_version}"
    )


def test_setup_node_action_has_one_pin() -> None:
    documented = _document_rows("Baseline")["setup-node action"]
    pins = _action_pins("actions/setup-node")
    assert len(pins) == 1, f".github/workflows/ci.yml: expected one setup-node pin, found {pins!r}"
    sha, version = next(iter(pins.values()))
    actual = f"v{version}@{sha}"
    assert actual == documented, (
        f"docs/toolchain.md: setup-node action records {documented} but ci.yml pins {actual}"
    )

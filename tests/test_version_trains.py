"""Version-train drift guard: CI, Dockerfile and pyproject must agree.

Textual assertions (modelled on Ampy3's CI drift guard): every
'python-version' in 'ci.yml' must match the Dockerfile Python
major.minor, every 'node-version' must match the Dockerfile Node major,
and the 'pyproject.toml' 'requires-python' floor must not be above the
CI Python. Aligning CI up to the Docker trains (D21) is only safe while
these stay in step; bumping one train without the others fails here.
"""

from __future__ import annotations

import re
import tomllib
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

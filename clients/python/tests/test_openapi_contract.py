"""The OpenAPI contract script: real snapshot plus synthetic failures."""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pydantic import BaseModel
from quoin_devtools.client import ContractReport as SharedContractReport

from dispatch_client.operations import default_registry
from dispatch_client.registry import OperationRegistry

PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "scripts" / "check_openapi_contract.py"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_openapi_contract", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses with slots resolve their module through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


contract = load_script()


@pytest.fixture(scope="module")
def snapshot() -> dict[str, Any]:
    return json.loads(contract.OPENAPI_PATH.read_text(encoding="utf-8"))


@pytest.fixture()
def registry() -> OperationRegistry:
    return default_registry()


def check(registry_: OperationRegistry, snapshot_: dict[str, Any]):
    return contract.check_contract(registry_, snapshot_)


# -- the real snapshot ---------------------------------------------------------


def test_real_snapshot_has_no_failures(registry, snapshot) -> None:
    report = check(registry, snapshot)
    assert report.failures == []
    assert report.registered == len(registry)


def test_script_exits_zero_against_the_committed_snapshot() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=PROJECT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failure(s)" in result.stdout


def test_main_returns_1_for_a_broken_snapshot(tmp_path: Path, snapshot: dict[str, Any]) -> None:
    broken = copy.deepcopy(snapshot)
    del broken["paths"]["/api/v1/auth/me"]
    path = tmp_path / "openapi.json"
    path.write_text(json.dumps(broken), encoding="utf-8")
    assert contract.main(["--openapi", str(path)]) == 1


# -- synthetic failures --------------------------------------------------------


def test_registered_operation_missing_from_snapshot_is_a_failure(registry, snapshot) -> None:
    broken = copy.deepcopy(snapshot)
    del broken["paths"]["/api/v1/tasks/{task_id}"]["get"]
    report = check(registry, broken)
    assert report.ok is False
    assert any(
        "tasks.get: GET /api/v1/tasks/{task_id} is missing" in failure
        for failure in report.failures
    )


def test_unregistered_snapshot_path_is_only_a_warning(registry, snapshot) -> None:
    extended = copy.deepcopy(snapshot)
    extended["paths"]["/api/v1/brand-new"] = {"get": {}}
    report = check(registry, extended)
    assert report.ok is True
    assert any("GET /api/v1/brand-new" in warning for warning in report.warnings)


def test_path_parameter_not_declared_in_snapshot_is_a_failure(registry, snapshot) -> None:
    broken = copy.deepcopy(snapshot)
    broken["paths"]["/api/v1/tasks/{task_id}"]["get"].pop("parameters")
    report = check(registry, broken)
    assert any(
        "path parameter 'task_id' is not declared in the contract operation" in failure
        for failure in report.failures
    )


def test_operation_path_parameter_mismatch_is_a_failure(snapshot) -> None:
    operation = replace(default_registry().get("tasks.get"), path_params=())
    report = check(OperationRegistry((operation,)), snapshot)
    assert any("is not declared on the operation" in failure for failure in report.failures)


def test_missing_model_schema_is_a_failure(registry, snapshot) -> None:
    broken = copy.deepcopy(snapshot)
    del broken["components"]["schemas"]["TaskRead"]
    report = check(registry, broken)
    assert any("model TaskRead has no schema" in failure for failure in report.failures)


def test_required_field_not_required_by_snapshot_is_a_failure(registry, snapshot) -> None:
    broken = copy.deepcopy(snapshot)
    broken["components"]["schemas"]["TaskRead"]["required"].remove("id")
    report = check(registry, broken)
    assert any("requires ['id']" in failure for failure in report.failures)


class NotGeneratedModel(BaseModel):
    value: int


def test_model_that_is_not_generated_is_a_failure(registry, snapshot) -> None:
    operation = replace(default_registry().get("tasks.get"), response_model=NotGeneratedModel)
    report = check(OperationRegistry((operation,)), snapshot)
    assert any("is not a generated wire model" in failure for failure in report.failures)


def test_report_lists_execute_only_operations(registry, snapshot) -> None:
    report = check(registry, snapshot)
    text = contract.format_report(report, registry)
    assert "execute()-only: comments.create, comments.list" in text


def test_script_delegates_generic_contract_helpers_to_quoin_devtools() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "from quoin_devtools.client import" in source
    assert contract.ContractReport is SharedContractReport
    for duplicate in (
        "class ContractReport",
        "def _normalize",
        "def _schema_index",
        "def _resolve_ref",
        "def _declared_path_parameters",
        "HTTP_METHODS =",
    ):
        assert duplicate not in source, duplicate

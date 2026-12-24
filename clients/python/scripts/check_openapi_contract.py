"""Cross-check the operation registry against the committed OpenAPI snapshot.

Reads ``contracts/openapi-v1.json`` from the Dispatch repository root (``ROOT`` is
``parents[3]``, the same anchor as ``generate_models.py``) and verifies:

- every registered ``(method, path)`` exists in the snapshot (a **failure**);
- a snapshot path not yet registered is a **warning** (the client grows
  incrementally);
- every path parameter is declared both on the operation and in the snapshot;
- every request/response model the registry references is a generated wire
  model that exists in the snapshot's schemas;
- the generated model's required fields are a subset of the snapshot schema's
  required fields (full schema equality is deliberately not asserted: Dispatch
  may add optional fields without breaking the client).

Exit code 0 when there are no failures, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dispatch_client.models import _generated
from dispatch_client.operations import default_registry
from dispatch_client.registry import Operation, OperationRegistry, path_placeholders
from dispatch_client.resources import typed_operation_ids

ROOT = Path(__file__).resolve().parents[3]
OPENAPI_PATH = ROOT / "contracts" / "openapi-v1.json"
API_PREFIX = "/api/v1"
HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "trace"})


@dataclass(slots=True)
class ContractReport:
    """Failures block a release; warnings are the incremental-growth list."""

    registered: int = 0
    typed: frozenset[str] = frozenset()
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def check_contract(registry: OperationRegistry, snapshot: Mapping[str, Any]) -> ContractReport:
    """Run every contract check for ``registry`` against ``snapshot``."""
    report = ContractReport(registered=len(registry), typed=typed_operation_ids())
    paths = snapshot.get("paths") or {}
    schemas = (snapshot.get("components") or {}).get("schemas") or {}
    schema_index = _schema_index(schemas)
    registered_routes: set[tuple[str, str]] = set()

    for operation in registry:
        key = f"{API_PREFIX}{operation.path}"
        method = operation.method.lower()
        registered_routes.add((method, key))
        document = (paths.get(key) or {}).get(method)
        if document is None:
            report.failures.append(
                f"{operation.id}: {operation.method} {key} is missing from "
                "contracts/openapi-v1.json"
            )
            continue
        _check_path_parameters(operation, key, document, snapshot, report)
        _check_model(operation.id, "request", operation.request_model, schema_index, report)
        _check_model(operation.id, "response", operation.response_model, schema_index, report)

    for path in sorted(paths):
        for method in sorted(m for m in paths[path] if m.lower() in HTTP_METHODS):
            if (method.lower(), path) not in registered_routes:
                report.warnings.append(
                    f"{method.upper()} {path} is in the snapshot but not registered yet"
                )
    return report


def format_report(report: ContractReport, registry: OperationRegistry) -> str:
    """Render the report as the operator-facing coverage summary."""
    ids = {operation.id for operation in registry}
    execute_only = sorted(ids - report.typed)
    lines = ["dispatch-client OpenAPI contract check"]
    lines.append(
        f"registered operations: {report.registered}"
        f" (typed resource methods: {len(report.typed)};"
        f" execute()-only: {', '.join(execute_only) or 'none'})"
    )
    lines.extend(f"warning: {warning}" for warning in report.warnings)
    lines.extend(f"failure: {failure}" for failure in report.failures)
    lines.append(f"{len(report.failures)} failure(s), {len(report.warnings)} warning(s)")
    return "\n".join(lines)


def _check_path_parameters(
    operation: Operation,
    key: str,
    document: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    report: ContractReport,
) -> None:
    operation_id = operation.id
    placeholders = path_placeholders(key)
    declared_in_snapshot = _declared_path_parameters(document, snapshot)
    for name in placeholders:
        if name not in operation.path_params:
            report.failures.append(
                f"{operation_id}: snapshot path parameter {name!r} is not declared on the operation"
            )
        if name not in declared_in_snapshot:
            report.failures.append(
                f"{operation_id}: path parameter {name!r} is not declared in the snapshot operation"
            )
    for name in operation.path_params:
        if name not in placeholders:
            report.failures.append(
                f"{operation_id}: operation path parameter {name!r} does not appear in {key}"
            )


def _declared_path_parameters(document: Mapping[str, Any], snapshot: Mapping[str, Any]) -> set[str]:
    names: set[str] = set()
    for parameter in document.get("parameters") or ():
        resolved = _resolve_ref(parameter, snapshot)
        if resolved.get("in") == "path" and resolved.get("name"):
            names.add(resolved["name"])
    return names


def _resolve_ref(value: Any, snapshot: Mapping[str, Any]) -> Any:
    ref = value.get("$ref") if isinstance(value, Mapping) else None
    if not ref:
        return value
    target: Any = snapshot
    for part in ref.lstrip("#/").split("/"):
        target = target[part]
    return target


def _check_model(
    operation_id: str,
    role: str,
    model: type | None,
    schema_index: Mapping[str, Mapping[str, Any]],
    report: ContractReport,
) -> None:
    if model is None:
        return
    name = model.__name__
    if getattr(_generated, name, None) is not model:
        report.failures.append(f"{operation_id}: {role} model {name} is not a generated wire model")
        return
    schema = schema_index.get(_normalize(name))
    if schema is None:
        report.failures.append(
            f"{operation_id}: {role} model {name} has no schema in contracts/openapi-v1.json"
        )
        return
    generated_required = {
        field_name for field_name, info in model.model_fields.items() if info.is_required()
    }
    snapshot_required = set(schema.get("required") or ())
    extra = sorted(generated_required - snapshot_required)
    if extra:
        report.failures.append(
            f"{operation_id}: {role} model {name} requires {extra} but the snapshot schema does not"
        )


def _normalize(name: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", name)


def _schema_index(schemas: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    index: dict[str, Mapping[str, Any]] = {}
    for name, schema in schemas.items():
        if isinstance(schema, Mapping):
            index.setdefault(_normalize(name), schema)
    return index


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--openapi",
        type=Path,
        default=OPENAPI_PATH,
        help="OpenAPI snapshot to check (default: contracts/openapi-v1.json)",
    )
    args = parser.parse_args(argv)
    snapshot = json.loads(args.openapi.read_text(encoding="utf-8"))
    registry = default_registry()
    registry.validate()
    report = check_contract(registry, snapshot)
    print(format_report(report, registry))
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())

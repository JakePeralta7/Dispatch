"""Custom-field definitions, project enablement and typed task values.

Creates the three tables of the custom-field slice:

* custom_field -- the workspace library (name, type, select options);
* project_custom_field -- a project's enablement plus required flag,
  default value and display order;
* task_custom_field_value -- one row per (task, field) with the canonical
  JSON value and typed projection columns (text/number/date/bool plus a
  GIN-indexed option id array for multi-select) so filters and sorts are
  indexed SQL instead of JSONB path scans.

Backfill mapping (documented, deterministic, legacy column untouched):

* every key of an existing Task.custom_fields object becomes one workspace
  field named exactly like the key (truncated to 100 characters, a numeric
  suffix on collision);
* the type is inferred from every non-empty value of that key in the
  workspace: all booleans -> checkbox; all numbers -> number; all strings
  shaped YYYY-MM-DD -> date; all lists of strings -> multi-select (options
  are the distinct strings, option id = slugified label, deduplicated);
  anything mixed or else -> text;
* text values keep strings, every other JSON value is stored as compact
  JSON text (truncated to the 2000-character API limit); invalid values for
  the inferred type are skipped;
* numbers outside the NUMERIC(24, 6) projection contract (more than 1e15 in
  magnitude, not finite, or finer than six decimal places) are skipped -- the
  value stays in the legacy JSONB column but has no typed row, so filters do
  not see a rounded approximation;
* multi-select options drop empty/whitespace labels, keep labels unique
  case-insensitively (a numeric suffix on collision) and stop at 100 options;
  values whose labels all dropped get no typed row;
* each project that used the key gets an enablement row (not required, no
  default) and each task value becomes one typed value row.

The legacy Task.custom_fields column is deliberately not rewritten, so
downgrade (dropping the three tables) loses nothing.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-20 00:00:00.000000

"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB = postgresql.JSONB(astext_type=sa.Text())

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_OPTION_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")

#: Same contract as app.services.custom_fields: the NUMERIC(24, 6) projection
#: holds at most 1e15 and six decimal places.
_MAX_NUMBER = Decimal("1e15")
_NUMBER_QUANTUM = Decimal("0.000001")
_MAX_TEXT_LENGTH = 2000
_MAX_OPTIONS = 100

#: Inlined fractional ordering (app.ordering is application code a migration
#: must not import: applied migrations are frozen but app modules evolve).
_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_KEY_WIDTH = 6
_INTEGER_OFFSET = len(_ALPHABET) ** _KEY_WIDTH // 2


def _encode_position(value: int) -> str:
    digits = ""
    number = value + _INTEGER_OFFSET
    while number:
        number, remainder = divmod(number, len(_ALPHABET))
        digits = _ALPHABET[remainder] + digits
    return (digits or _ALPHABET[0]).rjust(_KEY_WIDTH, _ALPHABET[0])


def _append_position(previous: str | None) -> str:
    if previous is None:
        return _encode_position(0)
    return _encode_position(int(previous, len(_ALPHABET)) - _INTEGER_OFFSET + 1)


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    ]


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == []


def _infer_type(values: list[Any]) -> str:
    if values and all(isinstance(value, bool) for value in values):
        return "checkbox"
    if values and all(
        isinstance(value, (int, float)) and not isinstance(value, bool) for value in values
    ):
        return "number"
    if values and all(isinstance(value, str) and _DATE_RE.match(value.strip()) for value in values):
        return "date"
    if values and all(
        isinstance(value, list) and all(isinstance(item, str) for item in value) for value in values
    ):
        return "multi_select"
    return "text"


def _option_id(label: str, used: set[str]) -> str:
    base = _OPTION_ID_RE.sub("-", label.strip()).strip("-_").lower()[:64] or "option"
    candidate = base
    suffix = 2
    while candidate in used:
        tail = f"-{suffix}"
        candidate = base[: 64 - len(tail)] + tail
        suffix += 1
    used.add(candidate)
    return candidate


def _unique_label(label: str, used: set[str]) -> str:
    """A non-empty label unique case-insensitively within one field."""
    base = label.strip()[:100] or "Option"
    candidate = base
    suffix = 2
    while candidate.casefold() in used:
        tail = f" ({suffix})"
        candidate = base[: 100 - len(tail)] + tail
        suffix += 1
    used.add(candidate.casefold())
    return candidate


def _text_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _canonical(
    field_type: str, value: Any, option_ids: dict[str, str]
) -> tuple[object, str | None, Decimal | None, date | None, bool | None, list[str] | None] | None:
    if _empty(value):
        return None
    if field_type == "checkbox":
        if not isinstance(value, bool):
            return None
        return (value, None, None, None, value, None)
    if field_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            number = Decimal(str(value))
            if not number.is_finite() or abs(number) > _MAX_NUMBER:
                # Outside the projection's range: the legacy column keeps it.
                return None
            quantized = number.quantize(_NUMBER_QUANTUM)
        except InvalidOperation, ValueError:
            return None
        if quantized != number:
            # The runtime rejects sub-quantum precision; do not store a
            # rounded approximation the API would never accept.
            return None
        return (value, None, quantized, None, None, None)
    if field_type == "date":
        if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
            return None
        try:
            parsed = date.fromisoformat(value.strip())
        except ValueError:
            return None
        return (parsed.isoformat(), None, None, parsed, None, None)
    if field_type == "multi_select":
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            return None
        ids: list[str] = []
        for item in value:
            mapped = option_ids.get(item.strip())
            if mapped is not None and mapped not in ids:
                ids.append(mapped)
        if not ids:
            return None
        return (ids, None, None, None, None, ids)
    text = _text_value(value)[:_MAX_TEXT_LENGTH]
    return (text, text, None, None, None, None)


def upgrade() -> None:
    op.create_table(
        "custom_field",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("field_type", sa.String(length=20), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("options", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("is_archived", sa.Boolean(), server_default=sa.false(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "field_type IN ('text', 'number', 'date', 'single_select', 'multi_select', 'checkbox')",
            name="ck_custom_field_field_type",
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "name", name="uq_custom_field_workspace_name"),
    )

    op.create_table(
        "project_custom_field",
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("field_id", sa.Integer(), nullable=False),
        sa.Column("is_required", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("default_value", JSONB, nullable=True),
        sa.Column("position_key", sa.Text(), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["project_id"], ["project.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["field_id"], ["custom_field.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("project_id", "field_id"),
    )

    op.create_table(
        "task_custom_field_value",
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("field_id", sa.Integer(), nullable=False),
        sa.Column("value_json", JSONB, nullable=False),
        sa.Column("value_text", sa.Text(), nullable=True),
        sa.Column("value_number", sa.Numeric(precision=24, scale=6), nullable=True),
        sa.Column("value_date", sa.Date(), nullable=True),
        sa.Column("value_bool", sa.Boolean(), nullable=True),
        sa.Column("option_ids", postgresql.ARRAY(sa.Text()), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["field_id"], ["custom_field.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("task_id", "field_id"),
    )

    _backfill()

    op.create_index("ix_custom_field_workspace_id", "custom_field", ["workspace_id"])
    op.create_index("ix_project_custom_field_field_id", "project_custom_field", ["field_id"])
    op.create_index(
        "ix_task_custom_field_value_field_text",
        "task_custom_field_value",
        ["field_id", "value_text"],
    )
    op.create_index(
        "ix_task_custom_field_value_field_number",
        "task_custom_field_value",
        ["field_id", "value_number"],
    )
    op.create_index(
        "ix_task_custom_field_value_field_date",
        "task_custom_field_value",
        ["field_id", "value_date"],
    )
    op.create_index(
        "ix_task_custom_field_value_field_bool",
        "task_custom_field_value",
        ["field_id", "value_bool"],
    )
    op.create_index(
        "ix_task_custom_field_value_option_ids",
        "task_custom_field_value",
        ["option_ids"],
        postgresql_using="gin",
    )


def _backfill() -> None:
    """Materialise definitions, project settings and values from legacy JSONB."""
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT id, project_id, workspace_id, custom_fields FROM task "
            "WHERE custom_fields IS NOT NULL "
            "AND jsonb_typeof(custom_fields) = 'object' ORDER BY id"
        )
    ).all()
    grouped: dict[tuple[int, str], list[tuple[int, int, Any]]] = {}
    for task_id, project_id, workspace_id, payload in rows:
        if not isinstance(payload, dict):
            continue
        for key, value in payload.items():
            if not isinstance(key, str) or key.strip() == "":
                continue
            grouped.setdefault((int(workspace_id), key), []).append(
                (int(task_id), int(project_id), value)
            )

    used_names: dict[int, set[str]] = {}
    last_position: dict[int, str] = {}
    insert_value = sa.text(
        "INSERT INTO task_custom_field_value "
        "(task_id, field_id, value_json, value_text, value_number, value_date, "
        "value_bool, option_ids) "
        "VALUES (:task_id, :field_id, CAST(:value_json AS jsonb), :value_text, "
        ":value_number, :value_date, :value_bool, :option_ids) "
        "ON CONFLICT (task_id, field_id) DO NOTHING"
    ).bindparams(sa.bindparam("option_ids", type_=postgresql.ARRAY(sa.Text())))
    insert_setting = sa.text(
        "INSERT INTO project_custom_field "
        "(project_id, field_id, is_required, default_value, position_key) "
        "VALUES (:project_id, :field_id, false, NULL, :position_key)"
    )

    for (workspace_id, key), entries in sorted(grouped.items()):
        values = [value for _task_id, _project_id, value in entries if not _empty(value)]
        field_type = _infer_type(values)
        names = used_names.setdefault(workspace_id, set())
        name = key.strip()[:100]
        suffix = 2
        while name.lower() in {existing.lower() for existing in names}:
            tail = f" ({suffix})"
            name = key.strip()[: 100 - len(tail)] + tail
            suffix += 1
        names.add(name)

        option_ids: dict[str, str] = {}
        options: list[dict[str, object]] = []
        if field_type == "multi_select":
            used_ids: set[str] = set()
            used_labels: set[str] = set()
            for value in values:
                for raw_label in value:
                    if not isinstance(raw_label, str):
                        continue
                    label = raw_label.strip()
                    if not label or label in option_ids or len(options) >= _MAX_OPTIONS:
                        continue
                    unique_label = _unique_label(label, used_labels)
                    option_id = _option_id(unique_label, used_ids)
                    option_ids[label] = option_id
                    options.append({"id": option_id, "label": unique_label, "color": None})

        field_id = int(
            bind.execute(
                sa.text(
                    "INSERT INTO custom_field "
                    "(workspace_id, name, field_type, description, options, is_archived) "
                    "VALUES (:workspace_id, :name, :field_type, NULL, "
                    "CAST(:options AS jsonb), false) "
                    "RETURNING id"
                ),
                {
                    "workspace_id": workspace_id,
                    "name": name,
                    "field_type": field_type,
                    "options": json.dumps(options),
                },
            ).scalar_one()
        )

        project_ids = sorted({project_id for _task_id, project_id, _value in entries})
        for project_id in project_ids:
            position_key = _append_position(last_position.get(project_id))
            last_position[project_id] = position_key
            bind.execute(
                insert_setting,
                {"project_id": project_id, "field_id": field_id, "position_key": position_key},
            )

        for task_id, _project_id, value in entries:
            canonical = _canonical(field_type, value, option_ids)
            if canonical is None:
                continue
            value_json, value_text, value_number, value_date, value_bool, option_ids_value = (
                canonical
            )
            bind.execute(
                insert_value,
                {
                    "task_id": task_id,
                    "field_id": field_id,
                    "value_json": json.dumps(value_json, default=str),
                    "value_text": value_text,
                    "value_number": value_number,
                    "value_date": value_date,
                    "value_bool": value_bool,
                    "option_ids": option_ids_value,
                },
            )


def downgrade() -> None:
    op.drop_table("task_custom_field_value")
    op.drop_table("project_custom_field")
    op.drop_table("custom_field")

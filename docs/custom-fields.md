# Custom fields

Projects can define their own typed fields beyond the built-in task columns.
Definitions live in a workspace-wide library, and each project enables the
ones it needs:

- `GET/POST /api/v1/workspaces/{workspace_id}/custom-fields` and
  `GET/PATCH/DELETE .../{field_id}` manage the library (reads for workspace
  members, writes for workspace admins).
- `GET/POST /api/v1/projects/{project_id}/custom-fields` and
  `PATCH/DELETE .../{field_id}` manage a project's enablement, required flag,
  default value and display order (reads for project viewers, writes for
  project admins).

Supported types are `text`, `number`, `date` (ISO `YYYY-MM-DD`),
`single_select`, `multi_select` and `checkbox`. Select fields carry options
with a stable id, a label and an optional color; values store option ids and
accept either an id or a unique label on write. People and formula fields are
not implemented (they depend on multi-assignee and the deferred formula work).

Task values are written through the existing task create/patch endpoints with
`custom_field_values: [{field_id, value}]` (`value: null` clears) and are
returned on every task payload as `custom_field_values`. They are validated
against the project's enabled definitions, stored in a typed table with
indexes for filtering and sorting, and exposed in the list endpoint as:

- `custom_field_id` + `custom_field_value` (repeatable, paired) -- exact
  match per field; text values also accept a `~` prefix for a
  case-insensitive contains match; multi-select values match when the option
  is present;
- `custom_field_empty` (repeatable field id) -- tasks without a value;
- `custom_sort=<field_id>:asc|desc` -- order by the field's typed column
  (nulls last) before the default status/position order.

`Task.custom_fields` remains for backward compatibility: unknown keys stay
opaque, keys matching an enabled field name are validated as that field, and
typed writes mirror a rendered value (option labels for selects) back into
the object. Migration `0009` backfills definitions, project settings and
typed values from existing objects without rewriting the legacy column:
boolean-only keys become checkbox, number-only keys number, ISO-date-only
keys date, list-of-strings keys multi-select (options from the distinct
strings) and everything else text (non-string values stored as compact JSON
text).

Project archive export/import keeps carrying the legacy `custom_fields`
object; field definitions, project enablement and typed values are not part
of the archive (they are workspace-scoped metadata, not project content), so
an imported project keeps its values in the legacy object until fields are
enabled and values are re-entered.

Archiving a definition hides it from the library and blocks new enablement,
but projects that already enabled it keep using it (with its stored values)
until a project admin disables it there.

The number of enabled fields per project is capped by the runtime setting
`custom_fields_per_project_limit` (default 100, editable in Settings). The
cap is checked when enabling a field; lowering it never removes existing
enablement. Disabling a field that still has task values returns
409 `field_in_use`, and deleting a library definition a project still
enables returns 409 as well.

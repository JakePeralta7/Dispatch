/**
 * Custom-field value helpers shared by the task detail editors, the list
 * view columns/grouping and the client-side board/My Tasks filter replay.
 *
 * A field *definition* (CustomFieldRead) owns its type and select options;
 * a task stores bare {field_id, value} entries, and a project decides which
 * definitions are enabled, in what order, and whether they are required.
 * Everything here treats stored values as unknown: the server is the
 * validator, the UI only renders and compares them.
 */
import type {
  CustomFieldOption,
  CustomFieldRead,
  CustomFieldType,
  ProjectCustomFieldRead,
  TaskRead,
} from '../api/hooks';

export const CUSTOM_FIELD_TYPE_LABELS: Record<CustomFieldType, string> = {
  text: 'Text',
  number: 'Number',
  date: 'Date',
  single_select: 'Single select',
  multi_select: 'Multi select',
  checkbox: 'Checkbox',
};

/** Field types whose values are option ids from the definition's options. */
export function isSelectFieldType(type: CustomFieldType): boolean {
  return type === 'single_select' || type === 'multi_select';
}

/** One task's stored value for a field, or undefined when never set. */
export function taskCustomFieldValue(
  task: Pick<TaskRead, 'custom_field_values'>,
  fieldId: number,
): unknown {
  return task.custom_field_values?.find((entry) => entry.field_id === fieldId)?.value;
}

/** True when no value is stored at all (checkbox false counts as stored). */
export function isUnsetCustomFieldValue(value: unknown): boolean {
  if (value === null || value === undefined) return true;
  if (typeof value === 'string') return value.trim() === '';
  if (Array.isArray(value)) return value.length === 0;
  return false;
}

/**
 * Required-field emptiness. The backend treats a checkbox as present when
 * it has any stored value (false included; only null clears it), so the
 * required check mirrors that instead of demanding a checked box.
 */
export function isEmptyCustomFieldValue(type: CustomFieldType, value: unknown): boolean {
  if (type === 'checkbox') return value === null || value === undefined;
  return isUnsetCustomFieldValue(value);
}

export function customFieldOption(
  field: Pick<CustomFieldRead, 'options'>,
  id: unknown,
): CustomFieldOption | undefined {
  const key = String(id);
  return field.options.find((option) => option.id === key);
}

function optionLabel(field: Pick<CustomFieldRead, 'options'>, id: unknown): string {
  return customFieldOption(field, id)?.label ?? String(id);
}

/** Human-readable value for tables, summaries and group headers. */
export function formatCustomFieldValue(field: CustomFieldRead, value: unknown): string {
  if (value === null || value === undefined) return '\u2014';
  switch (field.field_type) {
    case 'checkbox':
      return value === true ? 'Yes' : 'No';
    case 'single_select':
      return optionLabel(field, value);
    case 'multi_select': {
      const ids = Array.isArray(value) ? value : [value];
      if (ids.length === 0) return '\u2014';
      return ids.map((id) => optionLabel(field, id)).join(', ');
    }
    case 'number':
      return String(value);
    case 'date':
    case 'text':
      return isUnsetCustomFieldValue(value) ? '\u2014' : String(value);
    default:
      return String(value);
  }
}

/** Sortable primitive for a DataTable column over one field value. */
export function customFieldSortValue(field: CustomFieldRead, value: unknown): string | number {
  switch (field.field_type) {
    case 'number':
      return typeof value === 'number' && Number.isFinite(value) ? value : Number.NEGATIVE_INFINITY;
    case 'checkbox':
      return value === true ? 1 : 0;
    case 'single_select': {
      const index = field.options.findIndex((option) => option.id === String(value));
      return index === -1 ? field.options.length : index;
    }
    case 'multi_select':
    case 'date':
    case 'text':
      return isUnsetCustomFieldValue(value)
        ? ''
        : formatCustomFieldValue(field, value).toLowerCase();
    default:
      return '';
  }
}

/**
 * Client-side mirror of one custom-field filter pair, matching the server
 * semantics exactly (the list view is authoritative; the board and My Tasks
 * replay saved criteria locally):
 * - text is exact, unless the value starts with "~" (case-insensitive contains);
 * - date is exact ISO equality;
 * - select values accept a stable option id or a unique label;
 * - numbers compare numerically, multi-select checks containment;
 * - checkbox accepts true/false/1/0.
 */
export function customFieldValueMatches(
  field: CustomFieldRead | undefined,
  value: unknown,
  filterValue: string,
): boolean {
  if (filterValue.trim() === '') return true;
  const values = Array.isArray(value)
    ? value.map(String)
    : value === undefined || value === null
      ? []
      : [String(value)];
  switch (field?.field_type) {
    case 'checkbox': {
      const wanted = filterValue.trim().toLowerCase();
      if (wanted === 'true' || wanted === '1') return value === true;
      if (wanted === 'false' || wanted === '0') return value === false;
      return false;
    }
    case 'number': {
      const wanted = Number(filterValue.trim());
      return Number.isFinite(wanted) && values.some((item) => Number(item) === wanted);
    }
    case 'single_select':
    case 'multi_select': {
      const wanted = filterValue.trim().toLowerCase();
      const option =
        field.options.find((candidate) => candidate.id === filterValue) ??
        field.options.find((candidate) => candidate.label.toLowerCase() === wanted);
      if (option === undefined) return false;
      return field.field_type === 'single_select'
        ? String(value) === option.id
        : values.includes(option.id);
    }
    case 'date':
      return values.includes(filterValue.trim());
    case 'text':
      return filterValue.startsWith('~')
        ? typeof value === 'string' &&
            value.toLowerCase().includes(filterValue.slice(1).toLowerCase())
        : value === filterValue;
    default:
      return values.includes(filterValue);
  }
}

export function customFieldValuesEqual(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

export interface CustomFieldTaskGroup {
  key: string;
  label: string;
  /** Ordering weight inside one grouping (option order, checked first). */
  order: number;
  tasks: TaskRead[];
}

function groupKey(value: unknown): string {
  if (isUnsetCustomFieldValue(value)) return '__unset__';
  return Array.isArray(value) ? value.map(String).sort().join('|') : String(value);
}

function groupOrder(field: CustomFieldRead, value: unknown): number {
  if (isUnsetCustomFieldValue(value)) return Number.MAX_SAFE_INTEGER;
  if (field.field_type === 'checkbox') return value === true ? 0 : 1;
  if (isSelectFieldType(field.field_type)) {
    const first = Array.isArray(value) ? value[0] : value;
    const index = field.options.findIndex((option) => option.id === String(first));
    return index === -1 ? field.options.length : index;
  }
  return 0;
}

/**
 * Group the returned list client-side by one enabled field. Groups follow
 * option order for selects, checked-before-unchecked for checkboxes, then
 * alphabetical; the unset group is always last.
 */
export function groupTasksByCustomField(
  tasks: readonly TaskRead[],
  projectField: ProjectCustomFieldRead,
): CustomFieldTaskGroup[] {
  const field = projectField.field;
  const groups = new Map<string, CustomFieldTaskGroup>();
  for (const task of tasks) {
    const value = taskCustomFieldValue(task, field.id);
    const key = groupKey(value);
    const existing = groups.get(key);
    if (existing) {
      existing.tasks.push(task);
    } else {
      groups.set(key, {
        key,
        label: isUnsetCustomFieldValue(value) ? 'No value' : formatCustomFieldValue(field, value),
        order: groupOrder(field, value),
        tasks: [task],
      });
    }
  }
  return [...groups.values()].sort(
    (a, b) => a.order - b.order || a.label.localeCompare(b.label, undefined, { numeric: true }),
  );
}

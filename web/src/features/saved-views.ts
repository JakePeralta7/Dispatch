/**
 * Saved views and view-state codecs (EAB-83).
 *
 * A saved view is the server's `SavedFilterRead`: filter criteria plus a
 * layout (list/board/calendar/timeline), a sort, a grouping key, the visible list
 * columns and a sharing scope. The URL stays the source of truth: applying a
 * view materialises its fields into search params (no `?view_id=` marker to go
 * stale), exactly like applying saved-filter criteria did before.
 *
 * `group_by` predates views as a bare custom-field id (`group_by=3`); it is
 * normalised to `field:3`, and the server accepts the same keys for ordering.
 */

import type { ProjectCustomFieldRead, SavedFilterRead, TaskRead } from '../api/types';
import { groupTasksByCustomField } from './custom-fields';
import {
  applyFiltersToSearchParams,
  filtersFromCriteria,
  type TaskFilterCriteria,
  type TaskSort,
  taskSortParam,
} from './project-filters';
import { addDaysISO, localTodayISO } from './shared/dates';
import { TASK_PRIORITY_LABELS } from './task-vocabulary';

export const VIEW_LAYOUTS = ['list', 'board', 'calendar', 'timeline'] as const;
export type SavedViewLayout = (typeof VIEW_LAYOUTS)[number];

export const SAVED_VIEW_SHARINGS = ['private', 'project'] as const;
export type SavedViewSharing = (typeof SAVED_VIEW_SHARINGS)[number];

export const CALENDAR_MODES = ['month', 'week'] as const;
export type CalendarMode = (typeof CALENDAR_MODES)[number];

export function isViewLayout(value: unknown): value is SavedViewLayout {
  return VIEW_LAYOUTS.some((layout) => layout === value);
}

export function isSavedViewSharing(value: unknown): value is SavedViewSharing {
  return SAVED_VIEW_SHARINGS.some((sharing) => sharing === value);
}

export function isCalendarMode(value: unknown): value is CalendarMode {
  return CALENDAR_MODES.some((mode) => mode === value);
}

/** Parse `?view=` (absent/invalid means "no explicit view"). */
export function parseProjectView(raw: string | null): SavedViewLayout | null {
  return isViewLayout(raw) ? raw : null;
}

// --- grouping ------------------------------------------------------------------

/** Base grouping keys the server can order; custom fields add `field:<id>`. */
export const BASE_GROUP_BY = ['status', 'assignee', 'priority', 'due_date'] as const;

const GROUP_BY_PATTERN = /^field:[1-9]\d*$/;

/**
 * Normalise `?group_by=`: a bare positive id keeps the old list-view meaning
 * (group by that custom field), everything else must be a known key.
 */
export function parseGroupBy(raw: string | null): string | null {
  if (raw === null || raw.trim() === '') return null;
  const value = raw.trim();
  if (/^[1-9]\d*$/.test(value)) return `field:${value}`;
  if ((BASE_GROUP_BY as readonly string[]).includes(value)) return value;
  return GROUP_BY_PATTERN.test(value) ? value : null;
}

export function groupByParam(groupBy: string | null): string {
  return groupBy ?? '';
}

/** Server replay suffix for grouping (empty when ungrouped). */
export function buildTaskGroupQuery(groupBy: string | null): string {
  return groupBy === null ? '' : `&group_by=${encodeURIComponent(groupBy)}`;
}

export function groupByOptions(
  fields: readonly ProjectCustomFieldRead[],
): { value: string; label: string }[] {
  return [
    { value: 'status', label: 'Status' },
    { value: 'assignee', label: 'Assignee' },
    { value: 'priority', label: 'Priority' },
    { value: 'due_date', label: 'Due date' },
    ...fields.map((projectField) => ({
      value: `field:${projectField.field.id}`,
      label: projectField.field.name,
    })),
  ];
}

export interface TaskGroup {
  key: string;
  label: string;
  tasks: TaskRead[];
}

type DueBucketKey = 'overdue' | 'today' | 'week' | 'later' | 'none';

function dueBucket(dueDate: string | null, todayISO: string): DueBucketKey {
  if (dueDate === null) return 'none';
  if (dueDate < todayISO) return 'overdue';
  if (dueDate === todayISO) return 'today';
  if (dueDate <= addDaysISO(todayISO, 7)) return 'week';
  return 'later';
}

const DUE_BUCKET_LABELS: Record<DueBucketKey, string> = {
  overdue: 'Overdue',
  today: 'Today',
  week: 'This week',
  later: 'Later',
  none: 'No due date',
};

/**
 * Group a fetched task page for the list view. Groups keep first-seen order
 * (the server already ordered rows by the group key when `group_by` was
 * replayed), merging repeats so a page boundary can never duplicate a group.
 * Custom fields reuse the existing option-ordered grouping.
 */
export function groupTasks(
  tasks: readonly TaskRead[],
  groupBy: string | null,
  fields: readonly ProjectCustomFieldRead[] = [],
  todayISO: string = localTodayISO(),
): TaskGroup[] {
  if (groupBy === null) return [];
  if (groupBy.startsWith('field:')) {
    const fieldId = Number(groupBy.slice('field:'.length));
    const projectField = fields.find((candidate) => candidate.field.id === fieldId);
    if (projectField === undefined) return [];
    return groupTasksByCustomField(tasks, projectField).map((group) => ({
      key: group.key,
      label: group.label,
      tasks: group.tasks,
    }));
  }
  const groups = new Map<string, TaskGroup>();
  for (const task of tasks) {
    let key: string;
    let label: string;
    if (groupBy === 'status') {
      key = String(task.status_id);
      label = task.status.name;
    } else if (groupBy === 'assignee') {
      key = task.assignee_id === null ? 'none' : String(task.assignee_id);
      label = task.assignee?.display_name ?? 'Unassigned';
    } else if (groupBy === 'priority') {
      key = task.priority;
      label = TASK_PRIORITY_LABELS[task.priority];
    } else {
      const bucket = dueBucket(task.due_date, todayISO);
      key = bucket;
      label = DUE_BUCKET_LABELS[bucket];
    }
    const existing = groups.get(key);
    if (existing) existing.tasks.push(task);
    else groups.set(key, { key, label, tasks: [task] });
  }
  return [...groups.values()];
}

// --- list columns ---------------------------------------------------------------

export const BASE_LIST_COLUMNS = [
  { id: 'key', label: 'Key' },
  { id: 'title', label: 'Title' },
  { id: 'status', label: 'Status' },
  { id: 'flags', label: 'Flags' },
  { id: 'priority', label: 'Priority' },
  { id: 'assignee', label: 'Assignee' },
  { id: 'due_date', label: 'Due' },
  { id: 'start_date', label: 'Start' },
  { id: 'estimate', label: 'Estimate' },
  { id: 'created_at', label: 'Created' },
  { id: 'updated_at', label: 'Updated' },
] as const;

export const DEFAULT_LIST_COLUMNS = [
  'key',
  'title',
  'status',
  'flags',
  'priority',
  'assignee',
  'due_date',
];

const COLUMN_PATTERN =
  /^(key|title|status|flags|priority|assignee|due_date|start_date|estimate|created_at|updated_at|field:[1-9]\d*)$/;

/** Columns shown when the URL pins none: the defaults plus every enabled field. */
export function defaultVisibleColumns(fields: readonly ProjectCustomFieldRead[]): string[] {
  return [...DEFAULT_LIST_COLUMNS, ...fields.map((field) => `field:${field.field.id}`)];
}

/** Parse `?columns=` (unknown ids drop; empty means "use the defaults"). */
export function parseVisibleColumns(raw: string | null): string[] {
  if (raw === null || raw.trim() === '') return [];
  const seen = new Set<string>();
  const columns: string[] = [];
  for (const part of raw.split(',')) {
    const id = part.trim();
    if (id === '' || seen.has(id) || !COLUMN_PATTERN.test(id)) continue;
    seen.add(id);
    columns.push(id);
  }
  return columns;
}

export function visibleColumnsParam(columns: readonly string[]): string {
  return columns.join(',');
}

/** The pinned columns, or the default set when none are pinned. */
export function effectiveVisibleColumns(
  selected: readonly string[],
  fields: readonly ProjectCustomFieldRead[],
): string[] {
  return selected.length > 0 ? [...selected] : defaultVisibleColumns(fields);
}

export function columnLabel(id: string, fields: readonly ProjectCustomFieldRead[]): string {
  const base = BASE_LIST_COLUMNS.find((column) => column.id === id);
  if (base !== undefined) return base.label;
  if (id.startsWith('field:')) {
    const fieldId = Number(id.slice('field:'.length));
    return fields.find((candidate) => candidate.field.id === fieldId)?.field.name ?? id;
  }
  return id;
}

// --- saved view <-> URL ------------------------------------------------------------

/** The saved sort string for the current sort controls (null when unsorted). */
export function savedSortValue(sort: TaskSort | null, customSort: string | null): string | null {
  if (customSort !== null) return `field:${customSort}`;
  const param = taskSortParam(sort);
  return param === '' ? null : param;
}

/**
 * Materialise a saved view into search params: criteria through the shared
 * filter codec (which preserves unrelated params like `?task=`), then layout,
 * sort, grouping and columns. Calendar mode/anchor are left alone so applying
 * a view does not jump the calendar.
 */
export function applySavedViewToSearchParams(
  params: URLSearchParams,
  saved: SavedFilterRead,
): URLSearchParams {
  const next = applyFiltersToSearchParams(
    params,
    filtersFromCriteria(saved.criteria as TaskFilterCriteria),
  );
  // Tolerate older payloads (fields added after a filter was saved).
  const layout = saved.layout ?? 'list';
  const sort = saved.sort ?? null;
  const groupBy = saved.group_by ?? null;
  const visible = saved.visible_columns ?? [];
  if (layout === 'board') next.delete('view');
  else next.set('view', layout);
  next.delete('sort');
  if (sort !== null) {
    // An explicit view sort wins over the criteria's legacy field sort...
    next.delete('custom_sort');
    if (sort.startsWith('field:')) next.set('custom_sort', sort.slice('field:'.length));
    else next.set('sort', sort);
  }
  // ...but when the view has no sort column (every pre-EAB-83 row), the
  // criteria custom_sort written above by the filter codec is preserved, so
  // old saved filters keep their field sort exactly like My Tasks.
  if (groupBy === null) next.delete('group_by');
  else next.set('group_by', groupBy);
  if (visible.length === 0) next.delete('columns');
  else next.set('columns', visible.join(','));
  return next;
}

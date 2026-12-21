/**
 * Project task filters (Task 12): one filter state shared by the board
 * (client-side over the columns payload), the list view (server query
 * params), My Tasks (client-side over already-fetched groups), and saved
 * filters (the exact API criteria shape persisted server-side).
 *
 * Criteria shape (mirrors the backend validator): {status_ids[],
 * status_category, assignee_id|'me', project_ids[], tag_ids[], due, q,
 * priority[], due_before, due_after, start_before, start_after,
 * created_by|'me', watcher|'me', completed, is_milestone,
 * custom_field_id[]/custom_field_value[] (positional pairs),
 * custom_field_empty[] (field ids), custom_sort ("<field_id>:asc|desc")}.
 * Tag matching is ANY-of (a task needs at least one selected tag), the
 * same semantics as the server-side `tag_id` list filter; priority
 * matching is ANY-of too. Date bounds are inclusive and exclude unset
 * dates, exactly like the SQL comparisons.
 *
 * Custom-field filter pairs are kept as one ordered list so the positional
 * id/value pairing of the API survives every surface (URL, saved criteria,
 * server replay); custom_field_empty covers "field has no value" and
 * custom_sort is the server-side field ordering.
 */

import type { CustomFieldRead, StatusCategory, TaskPriority, TaskRead } from '../api/hooks';
import type { BoardColumn } from './board/board';
import {
  customFieldValueMatches,
  isUnsetCustomFieldValue,
  taskCustomFieldValue,
} from './custom-fields';
import { localTodayISO } from './shared/dates';
import { type DueFilter, isDueFilter, isStatusCategory, isTaskPriority } from './task-vocabulary';

export type { DueFilter } from './task-vocabulary';

export type ApprovalState =
  'not_required' | 'pending' | 'approved' | 'changes_requested' | 'rejected' | 'cancelled';

export const APPROVAL_STATES: readonly ApprovalState[] = [
  'not_required',
  'pending',
  'approved',
  'changes_requested',
  'rejected',
  'cancelled',
];

export function isApprovalState(value: unknown): value is ApprovalState {
  return typeof value === 'string' && (APPROVAL_STATES as readonly string[]).includes(value);
}

export interface TaskFilterCriteria {
  status_ids?: number[];
  status_category?: StatusCategory;
  assignee_id?: number | 'me';
  project_ids?: number[];
  tag_ids?: number[];
  due?: DueFilter;
  q?: string;
  priority?: TaskPriority[];
  due_before?: string;
  due_after?: string;
  start_before?: string;
  start_after?: string;
  created_by?: number | 'me';
  watcher?: number | 'me';
  completed?: boolean;
  is_milestone?: boolean;
  approval_state?: ApprovalState[];
  approver_id?: number | 'me';
  custom_field_id?: number[];
  custom_field_value?: string[];
  custom_field_empty?: number[];
  custom_sort?: string;
}

/** One positional custom_field_id/custom_field_value filter pair. */
export interface CustomFieldFilter {
  fieldId: number;
  value: string;
}

export interface ProjectTaskFilters {
  statusIds: number[];
  statusCategory: StatusCategory | null;
  assigneeId: number | 'me' | null;
  tagIds: number[];
  due: DueFilter | null;
  q: string;
  priority: TaskPriority[];
  dueBefore: string;
  dueAfter: string;
  startBefore: string;
  startAfter: string;
  createdById: number | 'me' | null;
  watcherId: number | 'me' | null;
  completed: boolean | null;
  milestone: boolean | null;
  approvalStates: ApprovalState[];
  approverId: number | 'me' | null;
  customFieldFilters: CustomFieldFilter[];
  customFieldEmpty: number[];
  /** "<field_id>:asc|desc" for the server-side field sort. */
  customSort: string | null;
}

export const EMPTY_FILTERS: ProjectTaskFilters = {
  statusIds: [],
  statusCategory: null,
  assigneeId: null,
  tagIds: [],
  due: null,
  q: '',
  priority: [],
  dueBefore: '',
  dueAfter: '',
  startBefore: '',
  startAfter: '',
  createdById: null,
  watcherId: null,
  completed: null,
  milestone: null,
  approvalStates: [],
  approverId: null,
  customFieldFilters: [],
  customFieldEmpty: [],
  customSort: null,
};

/**
 * One filter concept and every direction it is encoded in: saved-filter
 * criteria (the API shape), URL search params and the server replay query.
 * This table is the codec's single source: adding a filter means adding one
 * spec, and every encoder below picks it up in all three shapes.
 */
interface FilterFieldSpec {
  readonly criteriaKey: keyof TaskFilterCriteria;
  readonly field: keyof ProjectTaskFilters;
  /** URL and server-list param name (repeatable when multi). */
  readonly param: string;
  readonly multi: boolean;
  /** API criteria value; undefined omits the key. */
  readonly toCriteria: (value: FilterValue) => unknown;
  /** Tolerant decoder for stored criteria (externally shaped data). */
  readonly fromCriteria: (raw: unknown) => FilterValue;
  /** Tolerant decoder for URL/server params; malformed entries drop. */
  readonly fromParams: (values: readonly string[]) => FilterValue;
  /** Param values; an empty list omits the param entirely. */
  readonly toParams: (value: FilterValue) => string[];
}

type FilterValue = ProjectTaskFilters[keyof ProjectTaskFilters];

function intList(value: unknown): number[] {
  return Array.isArray(value)
    ? value.filter((item): item is number => typeof item === 'number' && Number.isFinite(item))
    : [];
}

function parsePositiveIntList(values: readonly string[]): number[] {
  const seen = new Set<number>();
  const ids: number[] = [];
  for (const raw of values) {
    if (raw.trim() === '') continue;
    const parsed = Number(raw);
    if (Number.isInteger(parsed) && parsed > 0 && !seen.has(parsed)) {
      seen.add(parsed);
      ids.push(parsed);
    }
  }
  return ids;
}

function parseAssigneeId(raw: string | null): number | 'me' | null {
  if (raw === 'me') return 'me';
  if (raw === null || raw.trim() === '') return null;
  const parsed = Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** Strict YYYY-MM-DD (the server's date bind format); anything else drops. */
export function isIsoDate(value: unknown): value is string {
  if (typeof value !== 'string' || !ISO_DATE.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

function parseIsoDate(raw: string | null): string {
  return raw !== null && isIsoDate(raw) ? raw : '';
}

function parseBoolean(raw: string | null): boolean | null {
  if (raw === 'true') return true;
  if (raw === 'false') return false;
  return null;
}

/** Repeatable priority values, unknown entries dropped and duplicates collapsed. */
function parsePriorityList(values: readonly string[]): TaskPriority[] {
  const seen = new Set<TaskPriority>();
  const priorities: TaskPriority[] = [];
  for (const raw of values) {
    if (isTaskPriority(raw) && !seen.has(raw)) {
      seen.add(raw);
      priorities.push(raw);
    }
  }
  return priorities;
}

/** A single-value id-or-'me' field (assignee, creator, watcher). */
function userIdField(
  criteriaKey: 'assignee_id' | 'created_by' | 'watcher' | 'approver_id',
  field: 'assigneeId' | 'createdById' | 'watcherId' | 'approverId',
  param: string,
): FilterFieldSpec {
  return {
    criteriaKey,
    field,
    param,
    multi: false,
    toCriteria: (value) => value ?? undefined,
    fromCriteria: (raw) =>
      raw === 'me' ? 'me' : typeof raw === 'number' && Number.isFinite(raw) ? raw : null,
    fromParams: (values) => parseAssigneeId(values[0] ?? null),
    toParams: (value) => (value === null ? [] : [String(value)]),
  };
}

/** A single inclusive ISO date bound ('' omits the param). */
function dateField(
  criteriaKey: 'due_before' | 'due_after' | 'start_before' | 'start_after',
  field: 'dueBefore' | 'dueAfter' | 'startBefore' | 'startAfter',
): FilterFieldSpec {
  return {
    criteriaKey,
    field,
    param: criteriaKey,
    multi: false,
    toCriteria: (value) => (value === '' ? undefined : value),
    fromCriteria: (raw) => (isIsoDate(raw) ? raw : ''),
    fromParams: (values) => parseIsoDate(values[0] ?? null),
    toParams: (value) => (value === '' ? [] : [String(value)]),
  };
}

/** status_ids/tag_ids share one repeatable-id codec on every surface. */
function idListField(
  criteriaKey: 'status_ids' | 'tag_ids',
  field: 'statusIds' | 'tagIds',
  param: string,
): FilterFieldSpec {
  return {
    criteriaKey,
    field,
    param,
    multi: true,
    toCriteria: (value) =>
      Array.isArray(value) && value.length > 0 ? [...(value as number[])] : undefined,
    fromCriteria: intList,
    fromParams: parsePositiveIntList,
    toParams: (value) => (Array.isArray(value) ? (value as number[]).map(String) : []),
  };
}

const FILTER_FIELDS: readonly FilterFieldSpec[] = [
  idListField('status_ids', 'statusIds', 'status_id'),
  {
    criteriaKey: 'status_category',
    field: 'statusCategory',
    param: 'status_category',
    multi: false,
    toCriteria: (value) => value ?? undefined,
    fromCriteria: (raw) => (isStatusCategory(raw) ? raw : null),
    fromParams: (values) => (isStatusCategory(values[0]) ? (values[0] as StatusCategory) : null),
    toParams: (value) => (value === null ? [] : [String(value)]),
  },
  userIdField('assignee_id', 'assigneeId', 'assignee_id'),
  idListField('tag_ids', 'tagIds', 'tag_id'),
  {
    criteriaKey: 'due',
    field: 'due',
    param: 'due',
    multi: false,
    toCriteria: (value) => value ?? undefined,
    fromCriteria: (raw) => (isDueFilter(raw) ? raw : null),
    fromParams: (values) => (isDueFilter(values[0]) ? (values[0] as DueFilter) : null),
    toParams: (value) => (value === null ? [] : [String(value)]),
  },
  {
    criteriaKey: 'q',
    field: 'q',
    param: 'q',
    multi: false,
    toCriteria: (value) => {
      const text = typeof value === 'string' ? value.trim() : '';
      return text === '' ? undefined : text;
    },
    fromCriteria: (raw) => (typeof raw === 'string' ? raw : ''),
    fromParams: (values) => values[0] ?? '',
    toParams: (value) => (typeof value === 'string' && value !== '' ? [value] : []),
  },
  {
    criteriaKey: 'priority',
    field: 'priority',
    param: 'priority',
    multi: true,
    toCriteria: (value) =>
      Array.isArray(value) && value.length > 0 ? [...(value as TaskPriority[])] : undefined,
    fromCriteria: (raw) => (Array.isArray(raw) ? raw.filter(isTaskPriority) : []),
    fromParams: parsePriorityList,
    toParams: (value) => (Array.isArray(value) ? (value as TaskPriority[]).map(String) : []),
  },
  dateField('due_before', 'dueBefore'),
  dateField('due_after', 'dueAfter'),
  dateField('start_before', 'startBefore'),
  dateField('start_after', 'startAfter'),
  userIdField('created_by', 'createdById', 'created_by'),
  userIdField('watcher', 'watcherId', 'watcher'),
  {
    criteriaKey: 'approval_state',
    field: 'approvalStates',
    param: 'approval_state',
    multi: true,
    toCriteria: (value) =>
      Array.isArray(value) && value.length > 0 ? [...(value as ApprovalState[])] : undefined,
    fromCriteria: (raw) => (Array.isArray(raw) ? raw.filter(isApprovalState) : []),
    fromParams: (values) => {
      const seen = new Set<ApprovalState>();
      return values.filter((value): value is ApprovalState => {
        if (!isApprovalState(value) || seen.has(value)) return false;
        seen.add(value);
        return true;
      });
    },
    toParams: (value) => (Array.isArray(value) ? (value as ApprovalState[]).map(String) : []),
  },
  userIdField('approver_id', 'approverId', 'approver_id'),
  {
    criteriaKey: 'completed',
    field: 'completed',
    param: 'completed',
    multi: false,
    toCriteria: (value) => value ?? undefined,
    fromCriteria: (raw) => (typeof raw === 'boolean' ? raw : null),
    fromParams: (values) => parseBoolean(values[0] ?? null),
    toParams: (value) => (value === null ? [] : [String(value)]),
  },
  {
    criteriaKey: 'is_milestone',
    field: 'milestone',
    param: 'is_milestone',
    multi: false,
    toCriteria: (value) => value ?? undefined,
    fromCriteria: (raw) => (typeof raw === 'boolean' ? raw : null),
    fromParams: (values) => parseBoolean(values[0] ?? null),
    toParams: (value) => (value === null ? [] : [String(value)]),
  },
];

const CUSTOM_FIELD_PARAM_NAMES = [
  'custom_field_id',
  'custom_field_value',
  'custom_field_empty',
  'custom_sort',
] as const;

/** Every param name the codec reads or writes (cross-language contract). */
export const FILTER_PARAM_NAMES: readonly string[] = [
  ...FILTER_FIELDS.map((spec) => spec.param),
  ...CUSTOM_FIELD_PARAM_NAMES,
];

const CUSTOM_SORT_PATTERN = /^[1-9]\d*:(asc|desc)$/;

/** True for a well-formed custom sort param ("<field_id>:asc|desc"). */
export function isCustomSort(value: unknown): value is string {
  return typeof value === 'string' && CUSTOM_SORT_PATTERN.test(value);
}

/** Zip the repeatable id/value params positionally, dropping malformed pairs. */
function parseCustomFieldFilters(
  ids: readonly string[],
  values: readonly string[],
): CustomFieldFilter[] {
  const pairs: CustomFieldFilter[] = [];
  const seen = new Set<string>();
  const length = Math.min(ids.length, values.length);
  for (let index = 0; index < length; index += 1) {
    const fieldId = Number(ids[index]);
    const value = values[index] ?? '';
    if (!Number.isInteger(fieldId) || fieldId <= 0 || value === '') continue;
    const key = `${fieldId}:${value}`;
    if (seen.has(key)) continue;
    seen.add(key);
    pairs.push({ fieldId, value });
  }
  return pairs;
}

/** Append the custom-field group to a params object (pairing order kept). */
function appendCustomFieldParams(params: URLSearchParams, filters: ProjectTaskFilters): void {
  for (const pair of filters.customFieldFilters) {
    params.append('custom_field_id', String(pair.fieldId));
    params.append('custom_field_value', pair.value);
  }
  for (const fieldId of filters.customFieldEmpty) {
    params.append('custom_field_empty', String(fieldId));
  }
  if (isCustomSort(filters.customSort)) params.set('custom_sort', filters.customSort);
}

function filterValueOf(filters: ProjectTaskFilters, spec: FilterFieldSpec): FilterValue {
  return filters[spec.field];
}

function withValue(
  filters: ProjectTaskFilters,
  spec: FilterFieldSpec,
  value: FilterValue,
): ProjectTaskFilters {
  return { ...filters, [spec.field]: value } as ProjectTaskFilters;
}

/** Serialise the bar state to the API criteria shape (empties omitted). */
export function criteriaFromFilters(filters: ProjectTaskFilters): TaskFilterCriteria {
  const criteria: Record<string, unknown> = {};
  for (const spec of FILTER_FIELDS) {
    const encoded = spec.toCriteria(filterValueOf(filters, spec));
    if (encoded !== undefined) criteria[spec.criteriaKey] = encoded;
  }
  if (filters.customFieldFilters.length > 0) {
    criteria.custom_field_id = filters.customFieldFilters.map((pair) => pair.fieldId);
    criteria.custom_field_value = filters.customFieldFilters.map((pair) => pair.value);
  }
  if (filters.customFieldEmpty.length > 0) {
    criteria.custom_field_empty = [...filters.customFieldEmpty];
  }
  if (isCustomSort(filters.customSort)) criteria.custom_sort = filters.customSort;
  return criteria as TaskFilterCriteria;
}

/**
 * Parse stored criteria back into bar state (project_ids are page scope).
 * Server criteria are externally-shaped data: every field is guarded so a
 * malformed payload degrades to empty criteria instead of crashing the
 * board (non-array lists -> [], non-finite ids dropped, unknown enum
 * values -> null, non-string q -> '').
 */
export function filtersFromCriteria(criteria: TaskFilterCriteria): ProjectTaskFilters {
  const raw: Record<string, unknown> =
    criteria !== null && typeof criteria === 'object' ? (criteria as Record<string, unknown>) : {};
  let filters: ProjectTaskFilters = { ...EMPTY_FILTERS };
  for (const spec of FILTER_FIELDS) {
    filters = withValue(filters, spec, spec.fromCriteria(raw[spec.criteriaKey]));
  }
  const ids = intList(raw.custom_field_id).map(String);
  const values = Array.isArray(raw.custom_field_value)
    ? raw.custom_field_value.filter((item): item is string => typeof item === 'string')
    : [];
  return {
    ...filters,
    customFieldFilters: parseCustomFieldFilters(ids, values),
    customFieldEmpty: parsePositiveIntList(intList(raw.custom_field_empty).map(String)),
    customSort: isCustomSort(raw.custom_sort) ? raw.custom_sort : null,
  };
}

export function isEmptyFilters(filters: ProjectTaskFilters): boolean {
  return (
    filters.statusIds.length === 0 &&
    filters.statusCategory === null &&
    filters.assigneeId === null &&
    filters.tagIds.length === 0 &&
    filters.due === null &&
    filters.q.trim() === '' &&
    filters.priority.length === 0 &&
    filters.dueBefore === '' &&
    filters.dueAfter === '' &&
    filters.startBefore === '' &&
    filters.startAfter === '' &&
    filters.createdById === null &&
    filters.watcherId === null &&
    filters.completed === null &&
    filters.milestone === null &&
    filters.approvalStates.length === 0 &&
    filters.approverId === null &&
    filters.customFieldFilters.length === 0 &&
    filters.customFieldEmpty.length === 0 &&
    filters.customSort === null
  );
}

/** Structural comparison used to decide whether a URL write is needed. */
export function filtersEqual(a: ProjectTaskFilters, b: ProjectTaskFilters): boolean {
  return (
    a.statusIds.join(',') === b.statusIds.join(',') &&
    a.statusCategory === b.statusCategory &&
    a.assigneeId === b.assigneeId &&
    a.tagIds.join(',') === b.tagIds.join(',') &&
    a.due === b.due &&
    a.q === b.q &&
    a.priority.join(',') === b.priority.join(',') &&
    a.dueBefore === b.dueBefore &&
    a.dueAfter === b.dueAfter &&
    a.startBefore === b.startBefore &&
    a.startAfter === b.startAfter &&
    a.createdById === b.createdById &&
    a.watcherId === b.watcherId &&
    a.completed === b.completed &&
    a.milestone === b.milestone &&
    a.approvalStates.join(',') === b.approvalStates.join(',') &&
    a.approverId === b.approverId &&
    a.customFieldFilters.length === b.customFieldFilters.length &&
    a.customFieldFilters.every(
      (pair, index) =>
        pair.fieldId === b.customFieldFilters[index]?.fieldId &&
        pair.value === b.customFieldFilters[index]?.value,
    ) &&
    a.customFieldEmpty.join(',') === b.customFieldEmpty.join(',') &&
    a.customSort === b.customSort
  );
}

/** Param values for every filter field (absent = omitted param). */
function paramValues(spec: FilterFieldSpec, params: URLSearchParams): string[] {
  if (!spec.multi) return params.has(spec.param) ? [params.get(spec.param) as string] : [];
  return params.getAll(spec.param);
}

function encodeParams(filters: ProjectTaskFilters): URLSearchParams {
  const params = new URLSearchParams();
  for (const spec of FILTER_FIELDS) {
    for (const value of spec.toParams(filterValueOf(filters, spec))) {
      params.append(spec.param, value);
    }
  }
  appendCustomFieldParams(params, filters);
  return params;
}

/**
 * Derive bar filters from URL search params (absent = EMPTY_FILTERS).
 * Malformed entries drop per-param (non-positive or non-integer ids
 * dropped and duplicates collapsed, unknown enum values and assignee
 * values fall back to null), keeping the valid subset. Syntactically valid
 * ids are kept even when no matching entity is loaded, matching
 * pre-migration behaviour (a saved filter could already carry ids of
 * since-deleted statuses/tags/members).
 */
export function filtersFromSearchParams(params: URLSearchParams): ProjectTaskFilters {
  let filters: ProjectTaskFilters = { ...EMPTY_FILTERS };
  for (const spec of FILTER_FIELDS) {
    filters = withValue(filters, spec, spec.fromParams(paramValues(spec, params)));
  }
  const sort = params.get('custom_sort');
  return {
    ...filters,
    customFieldFilters: parseCustomFieldFilters(
      params.getAll('custom_field_id'),
      params.getAll('custom_field_value'),
    ),
    customFieldEmpty: parsePositiveIntList(params.getAll('custom_field_empty')),
    customSort: isCustomSort(sort) ? sort : null,
  };
}

/**
 * Write filters onto a copy of the current search params: every filter
 * param is set from the filter state (defaults deleted, so stale/invalid
 * params are scrubbed on the next user change) and unrelated params
 * (?task=, ?view=, anything else) are preserved.
 */
export function applyFiltersToSearchParams(
  params: URLSearchParams,
  filters: ProjectTaskFilters,
): URLSearchParams {
  const next = new URLSearchParams(params);
  for (const spec of FILTER_FIELDS) next.delete(spec.param);
  for (const name of CUSTOM_FIELD_PARAM_NAMES) next.delete(name);
  for (const [key, value] of encodeParams(filters)) next.append(key, value);
  return next;
}

/** Query string (leading `&` per param) for the server-side list replay. */
export function buildTaskFilterQuery(filters: ProjectTaskFilters): string {
  // The server replay trims q; URL state keeps the raw text so the input
  // round-trips exactly while the user types.
  const query = encodeParams({ ...filters, q: filters.q.trim() }).toString();
  return query === '' ? '' : `&${query}`;
}

function addDaysISO(iso: string, days: number): string {
  const date = new Date(`${iso}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

/**
 * Client-side predicate mirroring the server list filters (used for the
 * board columns payload and My Tasks groups). `meId` resolves the 'me'
 * assignee criterion; q matches key, title, or derived description text.
 */
export function taskMatchesFilters(
  task: TaskRead,
  filters: ProjectTaskFilters,
  meId: number | null,
  todayISO: string = localTodayISO(),
  fields: readonly CustomFieldRead[] = [],
): boolean {
  if (filters.statusIds.length > 0 && !filters.statusIds.includes(task.status_id)) return false;
  if (filters.statusCategory !== null && task.status.category !== filters.statusCategory) {
    return false;
  }
  if (filters.assigneeId !== null) {
    const wanted = filters.assigneeId === 'me' ? meId : filters.assigneeId;
    // Any assignee matches, mirroring the server: the primary FK or a
    // co-assignee row.
    const assigned =
      task.assignee_id === wanted ||
      (task.assignees?.some((entry) => entry.user.id === wanted) ?? false);
    if (wanted === null || !assigned) return false;
  }
  if (filters.tagIds.length > 0 && !task.tag_ids.some((tagId) => filters.tagIds.includes(tagId))) {
    return false;
  }
  if (filters.due !== null) {
    if (filters.due === 'none') {
      if (task.due_date !== null) return false;
    } else if (task.due_date === null) {
      return false;
    } else if (filters.due === 'overdue') {
      if (task.due_date >= todayISO) return false;
    } else if (filters.due === 'today') {
      if (task.due_date !== todayISO) return false;
    } else if (task.due_date < todayISO || task.due_date > addDaysISO(todayISO, 7)) {
      return false;
    }
  }
  if (filters.priority.length > 0 && !filters.priority.includes(task.priority)) return false;
  if (
    filters.approvalStates.length > 0 &&
    !filters.approvalStates.includes(task.approval_state ?? 'not_required')
  ) {
    return false;
  }
  if (filters.approverId !== null) {
    const wanted = filters.approverId === 'me' ? meId : filters.approverId;
    if (wanted === null || !(task.approval_approver_ids ?? []).includes(wanted)) return false;
  }
  // Inclusive bounds exclude unset dates, mirroring the SQL comparisons.
  if (filters.dueBefore !== '' && (task.due_date === null || task.due_date > filters.dueBefore)) {
    return false;
  }
  if (filters.dueAfter !== '' && (task.due_date === null || task.due_date < filters.dueAfter)) {
    return false;
  }
  if (
    filters.startBefore !== '' &&
    (task.start_date === null || task.start_date > filters.startBefore)
  ) {
    return false;
  }
  if (
    filters.startAfter !== '' &&
    (task.start_date === null || task.start_date < filters.startAfter)
  ) {
    return false;
  }
  if (filters.createdById !== null) {
    const wanted = filters.createdById === 'me' ? meId : filters.createdById;
    if (wanted === null || task.creator_id !== wanted) return false;
  }
  if (filters.watcherId !== null) {
    // TaskRead only exposes the caller's own watch flag (watcher ids live on
    // the detail payload): the filter is exact when the requested watcher is
    // the caller, and otherwise left to the server-side list view instead of
    // hiding board tasks wrongly (the project page surfaces a notice).
    const wanted = filters.watcherId === 'me' ? meId : filters.watcherId;
    if (wanted !== null && wanted === meId && !task.watching) return false;
  }
  if (filters.completed !== null && (task.completed_at !== null) !== filters.completed) {
    return false;
  }
  if (filters.milestone !== null && task.is_milestone !== filters.milestone) return false;
  for (const pair of filters.customFieldFilters) {
    const field = fields.find((candidate) => candidate.id === pair.fieldId);
    if (!customFieldValueMatches(field, taskCustomFieldValue(task, pair.fieldId), pair.value)) {
      return false;
    }
  }
  for (const fieldId of filters.customFieldEmpty) {
    if (!isUnsetCustomFieldValue(taskCustomFieldValue(task, fieldId))) return false;
  }
  const needle = filters.q.trim().toLowerCase();
  if (needle !== '') {
    const haystacks = [task.key, task.title, task.description_text];
    if (!haystacks.some((value) => value.toLowerCase().includes(needle))) return false;
  }
  return true;
}

/** Filter every column's tasks client-side, keeping counts consistent. */
export function filterBoardColumns(
  columns: readonly BoardColumn[],
  filters: ProjectTaskFilters,
  meId: number | null,
  todayISO?: string,
  fields: readonly CustomFieldRead[] = [],
): BoardColumn[] {
  return columns.map((column) => {
    const tasks = column.tasks.filter((task) =>
      taskMatchesFilters(task, filters, meId, todayISO, fields),
    );
    return { ...column, tasks, task_count: tasks.length };
  });
}

// --- server-side sort (list view) ------------------------------------------

/** Fields accepted by the API `sort=field:direction` parameter. */
export const TASK_SORT_FIELDS = [
  'status',
  'position',
  'priority',
  'due_date',
  'start_date',
  'created_at',
  'updated_at',
  'title',
  'key',
  'assignee',
] as const;

export type TaskSortField = (typeof TASK_SORT_FIELDS)[number];
export type TaskSortDirection = 'asc' | 'desc';

export interface TaskSort {
  field: TaskSortField;
  direction: TaskSortDirection;
}

export const TASK_SORT_LABELS: Record<TaskSortField, string> = {
  status: 'Status',
  position: 'Status, then position',
  priority: 'Priority',
  due_date: 'Due date',
  start_date: 'Start date',
  created_at: 'Created',
  updated_at: 'Updated',
  title: 'Title',
  key: 'Task key',
  assignee: 'Assignee',
};

/** Sensible initial direction when a field is first picked. */
export function defaultSortDirection(field: TaskSortField): TaskSortDirection {
  return field === 'created_at' || field === 'updated_at' ? 'desc' : 'asc';
}

export function isTaskSortField(value: unknown): value is TaskSortField {
  return TASK_SORT_FIELDS.some((field) => field === value);
}

/** Parse the URL/API form `field:direction` (direction defaults to asc). */
export function parseTaskSort(raw: string | null): TaskSort | null {
  if (raw === null || raw.trim() === '') return null;
  const [field, direction = 'asc'] = raw.split(':');
  if (!isTaskSortField(field) || (direction !== 'asc' && direction !== 'desc')) return null;
  return { field, direction };
}

export function taskSortParam(sort: TaskSort | null): string {
  return sort === null ? '' : `${sort.field}:${sort.direction}`;
}

/** Server replay suffix for the list view (empty when unsorted). */
export function buildTaskSortQuery(sort: TaskSort | null): string {
  const param = taskSortParam(sort);
  return param === '' ? '' : `&sort=${param}`;
}

/**
 * Project task filters (Task 12): one filter state shared by the board
 * (client-side over the columns payload), the list view (server query
 * params), My Tasks (client-side over already-fetched groups), and saved
 * filters (the exact API criteria shape persisted server-side).
 *
 * Criteria shape (mirrors the backend validator): {status_ids[],
 * status_category, assignee_id|'me', project_ids[], tag_ids[], due, q}.
 * Tag matching is ANY-of (a task needs at least one selected tag), the
 * same semantics as the server-side `tag_id` list filter.
 */

import type { BoardColumn, StatusCategory, TaskRead } from '../api/hooks';
import { localTodayISO } from './shared/dates';

export type DueFilter = 'overdue' | 'today' | 'week' | 'none';

export interface TaskFilterCriteria {
  status_ids?: number[];
  status_category?: StatusCategory;
  assignee_id?: number | 'me';
  project_ids?: number[];
  tag_ids?: number[];
  due?: DueFilter;
  q?: string;
}

export interface ProjectTaskFilters {
  statusIds: number[];
  statusCategory: StatusCategory | null;
  assigneeId: number | 'me' | null;
  tagIds: number[];
  due: DueFilter | null;
  q: string;
}

export const EMPTY_FILTERS: ProjectTaskFilters = {
  statusIds: [],
  statusCategory: null,
  assigneeId: null,
  tagIds: [],
  due: null,
  q: '',
};

/** Serialise the bar state to the API criteria shape (empties omitted). */
export function criteriaFromFilters(filters: ProjectTaskFilters): TaskFilterCriteria {
  const criteria: TaskFilterCriteria = {};
  if (filters.statusIds.length > 0) criteria.status_ids = [...filters.statusIds];
  if (filters.statusCategory !== null) criteria.status_category = filters.statusCategory;
  if (filters.assigneeId !== null) criteria.assignee_id = filters.assigneeId;
  if (filters.tagIds.length > 0) criteria.tag_ids = [...filters.tagIds];
  if (filters.due !== null) criteria.due = filters.due;
  if (filters.q.trim() !== '') criteria.q = filters.q.trim();
  return criteria;
}

function intList(value: unknown): number[] {
  return Array.isArray(value)
    ? value.filter((item): item is number => typeof item === 'number' && Number.isFinite(item))
    : [];
}

const CATEGORIES: readonly string[] = ['todo', 'in_progress', 'done'];
const DUE_VALUES: readonly string[] = ['overdue', 'today', 'week', 'none'];

/**
 * Parse stored criteria back into bar state (project_ids are page scope).
 * Server criteria are externally-shaped data: every field is guarded so a
 * malformed payload degrades to empty criteria instead of crashing the
 * board (non-array lists → [], non-finite ids dropped, unknown enum
 * values → null, non-string q → '').
 */
export function filtersFromCriteria(criteria: TaskFilterCriteria): ProjectTaskFilters {
  const raw: Record<string, unknown> =
    criteria !== null && typeof criteria === 'object' ? (criteria as Record<string, unknown>) : {};
  const assignee = raw.assignee_id;
  return {
    statusIds: intList(raw.status_ids),
    statusCategory:
      typeof raw.status_category === 'string' && CATEGORIES.includes(raw.status_category)
        ? (raw.status_category as StatusCategory)
        : null,
    assigneeId:
      assignee === 'me'
        ? 'me'
        : typeof assignee === 'number' && Number.isFinite(assignee)
          ? assignee
          : null,
    tagIds: intList(raw.tag_ids),
    due:
      typeof raw.due === 'string' && DUE_VALUES.includes(raw.due) ? (raw.due as DueFilter) : null,
    q: typeof raw.q === 'string' ? raw.q : '',
  };
}

export function isEmptyFilters(filters: ProjectTaskFilters): boolean {
  return (
    filters.statusIds.length === 0 &&
    filters.statusCategory === null &&
    filters.assigneeId === null &&
    filters.tagIds.length === 0 &&
    filters.due === null &&
    filters.q.trim() === ''
  );
}

/**
 * URL search-param encoding of the same filter state (Task 47): individual
 * params named after the server replay params in buildTaskFilterQuery
 * (repeatable status_id/tag_id, status_category, assignee_id, due, q), so a
 * bookmarked project URL restores the exact filtered board/list. Absent
 * params mean EMPTY_FILTERS; malformed entries drop per-param (non-positive
 * or non-integer ids dropped and duplicates collapsed, unknown enum values
 * and assignee values fall back to null), keeping the valid subset.
 * Syntactically valid ids are kept even when no matching entity is loaded,
 * matching pre-migration behaviour (a saved filter could already carry ids
 * of since-deleted statuses/tags/members).
 */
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

/** Derive bar filters from URL search params (absent = EMPTY_FILTERS). */
export function filtersFromSearchParams(params: URLSearchParams): ProjectTaskFilters {
  const category = params.get('status_category');
  const due = params.get('due');
  return {
    statusIds: parsePositiveIntList(params.getAll('status_id')),
    statusCategory:
      category !== null && CATEGORIES.includes(category) ? (category as StatusCategory) : null,
    assigneeId: parseAssigneeId(params.get('assignee_id')),
    tagIds: parsePositiveIntList(params.getAll('tag_id')),
    due: due !== null && DUE_VALUES.includes(due) ? (due as DueFilter) : null,
    q: params.get('q') ?? '',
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
  next.delete('status_id');
  for (const statusId of filters.statusIds) next.append('status_id', String(statusId));
  if (filters.statusCategory === null) next.delete('status_category');
  else next.set('status_category', filters.statusCategory);
  if (filters.assigneeId === null) next.delete('assignee_id');
  else next.set('assignee_id', String(filters.assigneeId));
  next.delete('tag_id');
  for (const tagId of filters.tagIds) next.append('tag_id', String(tagId));
  if (filters.due === null) next.delete('due');
  else next.set('due', filters.due);
  if (filters.q === '') next.delete('q');
  else next.set('q', filters.q);
  return next;
}

/** Query string (leading `&` per param) for the server-side list replay. */
export function buildTaskFilterQuery(filters: ProjectTaskFilters): string {
  const params = new URLSearchParams();
  for (const statusId of filters.statusIds) params.append('status_id', String(statusId));
  if (filters.statusCategory !== null) params.set('status_category', filters.statusCategory);
  if (filters.assigneeId !== null) params.set('assignee_id', String(filters.assigneeId));
  for (const tagId of filters.tagIds) params.append('tag_id', String(tagId));
  if (filters.due !== null) params.set('due', filters.due);
  if (filters.q.trim() !== '') params.set('q', filters.q.trim());
  const query = params.toString();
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
): boolean {
  if (filters.statusIds.length > 0 && !filters.statusIds.includes(task.status_id)) return false;
  if (filters.statusCategory !== null && task.status.category !== filters.statusCategory) {
    return false;
  }
  if (filters.assigneeId !== null) {
    const wanted = filters.assigneeId === 'me' ? meId : filters.assigneeId;
    if (wanted === null || task.assignee_id !== wanted) return false;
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
): BoardColumn[] {
  return columns.map((column) => {
    const tasks = column.tasks.filter((task) => taskMatchesFilters(task, filters, meId, todayISO));
    return { ...column, tasks, task_count: tasks.length };
  });
}

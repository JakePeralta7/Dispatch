/**
 * Workload view helpers (E20): URL filter state, API query construction and
 * human labels. The server owns all bucket math and capacity comparisons;
 * these helpers only serialise filters and format values.
 */

import type { TaskPriority, WorkloadEstimateUnit, WorkloadGranularity } from '../api/types';
import { isTaskPriority } from './task-vocabulary';

export const WORKLOAD_GRANULARITIES = [
  'week',
  'month',
] as const satisfies readonly WorkloadGranularity[];

export const GRANULARITY_LABELS: Record<WorkloadGranularity, string> = {
  week: 'Week',
  month: 'Month',
};

export const ESTIMATE_UNIT_LABELS: Record<WorkloadEstimateUnit, string> = {
  points: 'Points',
  hours: 'Hours',
};

export interface WorkloadUrlState {
  granularity: WorkloadGranularity;
  from: string;
  to: string;
  projectId: number | null;
  priority: TaskPriority | '';
  assigneeId: number | null;
  includeSubtasks: boolean;
  includeUnassigned: boolean;
}

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

function parsePositiveId(raw: string | null): number | null {
  if (raw === null) return null;
  const parsed = Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

export function parseWorkloadUrlState(params: URLSearchParams): WorkloadUrlState {
  const granularity = params.get('granularity') === 'month' ? 'month' : 'week';
  const rawFrom = params.get('from') ?? '';
  const rawTo = params.get('to') ?? '';
  const priority = params.get('priority') ?? '';
  return {
    granularity,
    from: DATE_PATTERN.test(rawFrom) ? rawFrom : '',
    to: DATE_PATTERN.test(rawTo) ? rawTo : '',
    projectId: parsePositiveId(params.get('project')),
    priority: isTaskPriority(priority) ? priority : '',
    assigneeId: parsePositiveId(params.get('assignee')),
    includeSubtasks: params.get('subtasks') === '1',
    includeUnassigned: params.get('unassigned') !== '0',
  };
}

export function buildWorkloadQueryString(
  state: WorkloadUrlState,
  options: { includeProject: boolean },
): string {
  const query = new URLSearchParams();
  query.set('granularity', state.granularity);
  if (state.from !== '') query.set('date_from', state.from);
  if (state.to !== '') query.set('date_to', state.to);
  if (options.includeProject && state.projectId !== null) {
    query.set('project_ids', String(state.projectId));
  }
  if (state.priority !== '') query.set('priority', state.priority);
  if (state.assigneeId !== null) query.set('assignee_ids', String(state.assigneeId));
  if (state.includeSubtasks) query.set('include_subtasks', 'true');
  if (!state.includeUnassigned) query.set('include_unassigned', 'false');
  return query.toString();
}

export function unitLabel(unit: WorkloadEstimateUnit, value = 2): string {
  if (unit === 'hours') return value === 1 ? 'hour' : 'hours';
  return value === 1 ? 'point' : 'points';
}

export function formatLoad(value: number, unit: WorkloadEstimateUnit): string {
  return `${value} ${unitLabel(unit, value)}`;
}

export function formatPeriod(start: string, end: string): string {
  return start === end ? start : `${start} – ${end}`;
}

export function overCapacityPercent(estimateTotal: number, capacity: number): number {
  if (capacity <= 0) return estimateTotal > 0 ? 100 : 0;
  return Math.min(100, Math.round((estimateTotal / capacity) * 100));
}

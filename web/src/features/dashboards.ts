/**
 * Dashboard UI vocabulary and helpers (EAB-96).
 *
 * The server owns aggregation; this module only labels widget kinds, builds
 * default widget configs for the editor and turns a dashboard filter object
 * into human-readable chips. CSV downloads go through the API's text/csv
 * endpoints (the JSON client would try to parse them).
 */

import { API_BASE_URL, apiErrorFromBody } from '../api/client';
import type { DashboardFilters, DashboardSharing, DashboardWidgetKind } from '../api/types';

export const WIDGET_KINDS = [
  'count',
  'completion',
  'overdue',
  'workload',
  'goal',
  'portfolio',
  'time',
] as const;

export const TIME_GROUPS = ['user', 'project'] as const;
export type TimeGroup = (typeof TIME_GROUPS)[number];

export const COUNT_GROUPS = ['status', 'assignee', 'priority', 'custom_field'] as const;
export type CountGroup = (typeof COUNT_GROUPS)[number];

export const INTERVALS = ['day', 'week', 'month'] as const;
export type DashboardInterval = (typeof INTERVALS)[number];

export const OVERDUE_MODES = ['overdue', 'upcoming'] as const;
export type OverdueMode = (typeof OVERDUE_MODES)[number];

export const WIDGET_KIND_LABELS: Record<DashboardWidgetKind, string> = {
  count: 'Count',
  completion: 'Completion',
  overdue: 'Overdue',
  workload: 'Workload',
  goal: 'Goal progress',
  portfolio: 'Portfolio health',
  time: 'Tracked time',
};

export const TIME_GROUP_LABELS: Record<TimeGroup, string> = {
  user: 'User',
  project: 'Project',
};

export const COUNT_GROUP_LABELS: Record<CountGroup, string> = {
  status: 'Status',
  assignee: 'Assignee',
  priority: 'Priority',
  custom_field: 'Custom field',
};

/** The server's filter defaults; used to reset the filter form. */
export const EMPTY_DASHBOARD_FILTERS: DashboardFilters = {
  project_ids: [],
  status_ids: [],
  assignee_ids: [],
  priority: [],
  date_from: null,
  date_to: null,
  include_subtasks: false,
  timezone: 'UTC',
};

export const SHARING_LABELS: Record<DashboardSharing, string> = {
  private: 'Private',
  project: 'Project',
  workspace: 'Workspace',
};

export function isWidgetKind(value: string): value is DashboardWidgetKind {
  return (WIDGET_KINDS as readonly string[]).includes(value);
}

export function isCountGroup(value: string): value is CountGroup {
  return (COUNT_GROUPS as readonly string[]).includes(value);
}

export function isInterval(value: string): value is DashboardInterval {
  return (INTERVALS as readonly string[]).includes(value);
}

/** A kind's initial config; the server validates and fills defaults too. */
export function defaultWidgetConfig(kind: DashboardWidgetKind): Record<string, unknown> {
  if (kind === 'count') return { group_by: 'status' };
  if (kind === 'completion') return { interval: 'day', window_days: 30 };
  if (kind === 'overdue') return { mode: 'overdue', horizon_days: 7, limit: 10 };
  if (kind === 'workload') return { include_estimate: true };
  if (kind === 'time') return { group_by: 'user' };
  // Goal/portfolio widgets pick a target in the dialog; the server requires its id.
  return {};
}

/** One-line description of a stored widget config for list rows. */
export function widgetConfigSummary(
  kind: DashboardWidgetKind,
  config: Record<string, unknown>,
): string {
  if (kind === 'count') {
    const group = String(config.group_by ?? 'status');
    const field = config.field_id;
    return field === undefined
      ? (COUNT_GROUP_LABELS[group as CountGroup] ?? group)
      : `${COUNT_GROUP_LABELS[group as CountGroup]} #${String(field)}`;
  }
  if (kind === 'completion') {
    return `${String(config.interval ?? 'day')} buckets`;
  }
  if (kind === 'overdue') {
    return `${String(config.mode ?? 'overdue')}, next ${String(config.horizon_days ?? 7)} days`;
  }
  if (kind === 'workload') return 'open tasks and estimates';
  if (kind === 'time') return String(config.group_by ?? 'user') + ' breakdown';
  if (kind === 'goal') {
    return config.goal_id === undefined ? 'Goal' : `Goal #${String(config.goal_id)}`;
  }
  return config.portfolio_id === undefined
    ? 'Portfolio'
    : `Portfolio #${String(config.portfolio_id)}`;
}

/** Human-readable chips for the non-default parts of a filter object. */
export function filterChips(filters: DashboardFilters): string[] {
  // Generated filter fields are optional (server defaults fill them), so
  // every read normalises before counting.
  const projectIds = filters.project_ids ?? [];
  const statusIds = filters.status_ids ?? [];
  const assigneeIds = filters.assignee_ids ?? [];
  const priority = filters.priority ?? [];
  const chips: string[] = [];
  if (projectIds.length > 0) chips.push(`${projectIds.length} project(s)`);
  if (statusIds.length > 0) chips.push(`${statusIds.length} status(es)`);
  if (assigneeIds.length > 0) chips.push(`${assigneeIds.length} assignee(s)`);
  if (priority.length > 0) chips.push(`Priority: ${priority.join(', ')}`);
  if ((filters.date_from ?? null) !== null || (filters.date_to ?? null) !== null) {
    chips.push(`${filters.date_from ?? '…'} to ${filters.date_to ?? '…'}`);
  }
  if (filters.include_subtasks) chips.push('Subtasks included');
  if ((filters.timezone ?? 'UTC') !== 'UTC') chips.push(filters.timezone ?? 'UTC');
  return chips;
}

/** The RFC 6266 filename of a CSV response, or the caller's fallback. */
export function csvFilename(disposition: string | null, fallback: string): string {
  if (disposition === null) return fallback;
  const match = /filename="?([^";]+)"?/.exec(disposition);
  return match?.[1] ?? fallback;
}

/**
 * Fetch a CSV export with the session cookie and save it as a file.
 * Throws the canonical ApiError for a problem+json failure body.
 */
export async function downloadCsv(endpoint: string, fallbackName: string): Promise<void> {
  const response = await fetch(API_BASE_URL + endpoint, { credentials: 'same-origin' });
  if (!response.ok) {
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      body = undefined;
    }
    throw apiErrorFromBody(body, response.status, response.statusText, endpoint);
  }
  const blob = await response.blob();
  const filename = csvFilename(response.headers.get('content-disposition'), fallbackName);
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  // Safari can drop the download if the blob URL is revoked in the same tick.
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  csvFilename,
  defaultWidgetConfig,
  downloadCsv,
  EMPTY_DASHBOARD_FILTERS,
  filterChips,
  WIDGET_KIND_LABELS,
  WIDGET_KINDS,
  widgetConfigSummary,
} from './dashboards';

describe('dashboard helpers', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('derives widget options from the generated backend metadata', () => {
    expect([...WIDGET_KINDS]).toEqual([
      'count',
      'completion',
      'overdue',
      'workload',
      'goal',
      'portfolio',
      'time',
    ]);
    expect(WIDGET_KIND_LABELS.portfolio).toBe('Portfolio health');
  });

  it('builds the documented default config per widget kind', () => {
    expect(defaultWidgetConfig('count')).toEqual({ group_by: 'status' });
    expect(defaultWidgetConfig('completion')).toEqual({ interval: 'day', window_days: 30 });
    expect(defaultWidgetConfig('overdue')).toEqual({
      mode: 'overdue',
      horizon_days: 7,
      limit: 10,
    });
    expect(defaultWidgetConfig('workload')).toEqual({ include_estimate: true });
    expect(defaultWidgetConfig('time')).toEqual({ group_by: 'user' });
    expect(defaultWidgetConfig('goal')).toEqual({});
    expect(defaultWidgetConfig('portfolio')).toEqual({});
  });

  it('summarises stored widget configs', () => {
    expect(widgetConfigSummary('count', { group_by: 'assignee' })).toBe('Assignee');
    expect(widgetConfigSummary('count', { group_by: 'custom_field', field_id: 7 })).toBe(
      'Custom field #7',
    );
    expect(widgetConfigSummary('completion', { interval: 'week' })).toBe('week buckets');
    expect(widgetConfigSummary('overdue', { mode: 'upcoming', horizon_days: 14 })).toBe(
      'upcoming, next 14 days',
    );
    expect(widgetConfigSummary('workload', {})).toBe('open tasks and estimates');
    expect(widgetConfigSummary('goal', { goal_id: 5 })).toBe('Goal #5');
    expect(widgetConfigSummary('portfolio', { portfolio_id: 4 })).toBe('Portfolio #4');
  });

  it('describes only the non-default filters', () => {
    expect(filterChips(EMPTY_DASHBOARD_FILTERS)).toEqual([]);
    expect(
      filterChips({
        ...EMPTY_DASHBOARD_FILTERS,
        project_ids: [1, 2],
        status_ids: [3],
        assignee_ids: [4],
        priority: ['high'],
        date_from: '2026-01-01',
        date_to: '2026-01-31',
        include_subtasks: true,
        timezone: 'Europe/Berlin',
      }),
    ).toEqual([
      '2 project(s)',
      '1 status(es)',
      '1 assignee(s)',
      'Priority: high',
      '2026-01-01 to 2026-01-31',
      'Subtasks included',
      'Europe/Berlin',
    ]);
  });

  it('reads the filename from a content-disposition header', () => {
    expect(csvFilename('attachment; filename="dispatch-dashboard-3.csv"', 'x.csv')).toBe(
      'dispatch-dashboard-3.csv',
    );
    expect(csvFilename(null, 'fallback.csv')).toBe('fallback.csv');
  });

  it('downloads a CSV through a blob URL', async () => {
    const blob = new Blob(['Group,Count\nTodo,2\n'], { type: 'text/csv' });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        status: 200,
        statusText: 'OK',
        headers: new Headers({ 'content-disposition': 'attachment; filename="report.csv"' }),
        blob: async () => blob,
      })),
    );
    const createObjectURL = vi.fn(() => 'blob:report');
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true });
    Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    await downloadCsv('/dashboards/3/export?format=csv', 'fallback.csv');
    expect(createObjectURL).toHaveBeenCalledWith(blob);
    expect(click).toHaveBeenCalledTimes(1);
    // Revoked on the next tick so Safari can start the download first.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:report');
    click.mockRestore();
  });

  it('throws the canonical ApiError for a failed export', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: false,
        status: 404,
        statusText: 'Not Found',
        headers: new Headers(),
        json: async () => ({ code: 'not_found', detail: 'Dashboard not found.' }),
      })),
    );
    await expect(downloadCsv('/dashboards/9/export', 'x.csv')).rejects.toMatchObject({
      status: 404,
      code: 'not_found',
    });
  });
});

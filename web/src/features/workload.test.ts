import { describe, expect, it } from 'vitest';
import {
  buildWorkloadQueryString,
  formatLoad,
  formatPeriod,
  overCapacityPercent,
  parseWorkloadUrlState,
  unitLabel,
} from './workload';

describe('workload helpers', () => {
  it('parses and clamps URL state', () => {
    const state = parseWorkloadUrlState(
      new URLSearchParams(
        'granularity=month&from=2026-03-02&to=bad&project=4&priority=high&assignee=9&subtasks=1&unassigned=0',
      ),
    );
    expect(state).toEqual({
      granularity: 'month',
      from: '2026-03-02',
      to: '',
      projectId: 4,
      priority: 'high',
      assigneeId: 9,
      includeSubtasks: true,
      includeUnassigned: false,
    });
    expect(parseWorkloadUrlState(new URLSearchParams('priority=blocker&project=-1'))).toMatchObject(
      { granularity: 'week', priority: '', projectId: null, includeUnassigned: true },
    );
  });

  it('builds the API query string with optional filters', () => {
    const state = parseWorkloadUrlState(
      new URLSearchParams(
        'granularity=week&from=2026-03-02&to=2026-03-08&project=4&priority=urgent&assignee=9&subtasks=1&unassigned=0',
      ),
    );
    const query = new URLSearchParams(buildWorkloadQueryString(state, { includeProject: true }));
    expect(query.get('granularity')).toBe('week');
    expect(query.get('date_from')).toBe('2026-03-02');
    expect(query.get('date_to')).toBe('2026-03-08');
    expect(query.get('project_ids')).toBe('4');
    expect(query.get('priority')).toBe('urgent');
    expect(query.get('assignee_ids')).toBe('9');
    expect(query.get('include_subtasks')).toBe('true');
    expect(query.get('include_unassigned')).toBe('false');
    const projectRoute = new URLSearchParams(
      buildWorkloadQueryString(state, { includeProject: false }),
    );
    expect(projectRoute.has('project_ids')).toBe(false);
  });

  it('formats units and computes over-capacity bar widths', () => {
    expect(unitLabel('hours', 1)).toBe('hour');
    expect(unitLabel('hours', 3)).toBe('hours');
    expect(formatLoad(2, 'points')).toBe('2 points');
    expect(formatPeriod('2026-03-02', '2026-03-08')).toBe('2026-03-02 – 2026-03-08');
    expect(formatPeriod('2026-03-02', '2026-03-02')).toBe('2026-03-02');
    expect(overCapacityPercent(12, 10)).toBe(100);
    expect(overCapacityPercent(5, 10)).toBe(50);
    expect(overCapacityPercent(0, 0)).toBe(0);
    expect(overCapacityPercent(3, 0)).toBe(100);
  });
});

import { describe, expect, it } from 'vitest';
import type { TimeEntryRead } from '../api/types';
import {
  canManageEntry,
  currentWeekStart,
  formatDuration,
  formatHours,
  formatTimer,
  groupEntriesByDate,
  isMondayISO,
  mondayOfISO,
  TIMESHEET_STATUS_LABELS,
  weekRangeLabel,
} from './timeTracking';

function entry(overrides: Partial<TimeEntryRead> = {}): TimeEntryRead {
  return {
    id: 1,
    workspace_id: 1,
    project_id: 1,
    task_id: 5,
    task_key: 'DSP-1',
    task_title: 'Task',
    user_id: 3,
    user_display_name: 'Member Time',
    work_date: '2026-03-02',
    description: null,
    started_at: null,
    ended_at: null,
    duration_seconds: 3600,
    is_running: false,
    version: 1,
    created_at: '2026-03-02T00:00:00Z',
    updated_at: '2026-03-02T00:00:00Z',
    ...overrides,
  };
}

describe('timeTracking helpers', () => {
  it('formats durations, timer clocks and hours', () => {
    expect(formatDuration(null)).toBe('0m');
    expect(formatDuration(0)).toBe('0m');
    expect(formatDuration(30)).toBe('<1m');
    expect(formatDuration(45 * 60)).toBe('45m');
    expect(formatDuration(3900)).toBe('1h 5m');
    expect(formatDuration(7200)).toBe('2h');
    expect(formatTimer(3725)).toBe('01:02:05');
    expect(formatHours(5400)).toBe('1.50h');
    expect(formatHours(null)).toBe('0.00h');
  });

  it('computes ISO Mondays and week labels', () => {
    expect(mondayOfISO('2026-03-02')).toBe('2026-03-02');
    expect(mondayOfISO('2026-03-08')).toBe('2026-03-02');
    expect(mondayOfISO('2026-03-09')).toBe('2026-03-09');
    expect(isMondayISO('2026-03-02')).toBe(true);
    expect(isMondayISO('2026-03-03')).toBe(false);
    expect(isMondayISO('bad')).toBe(false);
    expect(currentWeekStart(new Date(2026, 2, 8, 12))).toBe('2026-03-02');
    expect(weekRangeLabel('2026-03-02')).toBe('Mar 2, 2026 - Mar 8, 2026');
  });

  it('groups entries by work date ascending with totals', () => {
    const groups = groupEntriesByDate([
      entry({ id: 1, work_date: '2026-03-03', duration_seconds: 900 }),
      entry({ id: 2, work_date: '2026-03-02', duration_seconds: 1800 }),
      entry({ id: 3, work_date: '2026-03-02', duration_seconds: null, is_running: true }),
    ]);
    expect(groups.map((group) => group.date)).toEqual(['2026-03-02', '2026-03-03']);
    expect(groups[0].totalSeconds).toBe(1800);
    expect(groups[0].entries).toHaveLength(2);
    expect(groups[1].totalSeconds).toBe(900);
  });

  it('decides entry management and labels statuses', () => {
    expect(canManageEntry(entry({ user_id: 3 }), 3, 'member')).toBe(true);
    expect(canManageEntry(entry({ user_id: 4 }), 3, 'member')).toBe(false);
    expect(canManageEntry(entry({ user_id: 4 }), 3, 'admin')).toBe(true);
    expect(canManageEntry(entry({ user_id: 3 }), 3, 'viewer')).toBe(false);
    expect(TIMESHEET_STATUS_LABELS.rejected).toBe('Changes requested');
  });
});

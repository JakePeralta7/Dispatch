import { describe, expect, it } from 'vitest';
import type { TaskRead } from '../api/types';
import {
  addDaysISO,
  anchorOrToday,
  calendarRange,
  dayOfMonth,
  groupTasksByDueDate,
  isSameMonth,
  isWeekend,
  monthRange,
  parseISODate,
  periodLabel,
  shiftAnchor,
  startOfWeekISO,
  tasksDueOn,
  undatedTaskCount,
  weekdayIndex,
  weekRange,
} from './calendar';

function task(id: number, due: string | null): TaskRead {
  return { id, due_date: due } as TaskRead;
}

describe('ISO date math', () => {
  it('parses strictly', () => {
    expect(parseISODate('2026-02-28')).toBe('2026-02-28');
    expect(parseISODate('2026-02-30')).toBeNull();
    expect(parseISODate('2026-2-3')).toBeNull();
    expect(parseISODate(null)).toBeNull();
  });

  it('adds days across month and year boundaries', () => {
    expect(addDaysISO('2026-12-31', 1)).toBe('2027-01-01');
    expect(addDaysISO('2026-03-01', -1)).toBe('2026-02-28');
  });

  it('starts weeks on Monday', () => {
    // 2026-01-01 is a Thursday.
    expect(weekdayIndex('2026-01-01')).toBe(3);
    expect(startOfWeekISO('2026-01-01')).toBe('2025-12-29');
    expect(weekdayIndex('2026-01-04')).toBe(6);
    expect(startOfWeekISO('2026-01-04')).toBe('2025-12-29');
  });

  it('builds a stable six-week month grid covering the month', () => {
    const range = monthRange('2026-02-15');
    expect(range.days).toHaveLength(42);
    expect(weekdayIndex(range.start)).toBe(0);
    expect(range.days).toContain('2026-02-01');
    expect(range.days).toContain('2026-02-28');
    expect(range.end).toBe(addDaysISO(range.start, 41));
    expect(range).toEqual(calendarRange('month', '2026-02-15'));
  });

  it('builds a one-week range', () => {
    const range = weekRange('2026-02-15');
    expect(range.days).toHaveLength(7);
    expect(range.start).toBe('2026-02-09');
    expect(range.end).toBe('2026-02-15');
  });

  it('shifts anchors by week or month, clamping the day', () => {
    expect(shiftAnchor('week', '2026-01-29', 1)).toBe('2026-02-05');
    expect(shiftAnchor('week', '2026-01-29', -1)).toBe('2026-01-22');
    expect(shiftAnchor('month', '2026-01-31', 1)).toBe('2026-02-28');
    expect(shiftAnchor('month', '2026-01-15', -1)).toBe('2025-12-15');
    expect(shiftAnchor('month', '2024-01-31', 1)).toBe('2024-02-29');
  });

  it('labels periods', () => {
    expect(periodLabel('month', '2026-02-15')).toBe('February 2026');
    expect(periodLabel('week', '2026-02-15')).toContain('Feb');
  });

  it('computes grid labels', () => {
    expect(dayOfMonth('2026-02-01')).toBe(1);
    expect(isWeekend('2026-02-14')).toBe(true); // Saturday
    expect(isWeekend('2026-02-13')).toBe(false);
    expect(isSameMonth('2026-02-28', '2026-02-15')).toBe(true);
    expect(isSameMonth('2026-03-01', '2026-02-15')).toBe(false);
  });

  it('falls back to today for a missing or invalid anchor', () => {
    expect(anchorOrToday('2026-02-15')).toBe('2026-02-15');
    expect(parseISODate(anchorOrToday('nope'))).not.toBeNull();
  });
});

describe('tasks by due date', () => {
  it('groups dated tasks and counts undated ones', () => {
    const tasks = [task(1, '2026-02-02'), task(2, null), task(3, '2026-02-02')];
    const byDate = groupTasksByDueDate(tasks);
    expect(byDate.get('2026-02-02')?.map((row) => row.id)).toEqual([1, 3]);
    expect(byDate.has('none')).toBe(false);
    expect(tasksDueOn(byDate, '2026-02-02')).toHaveLength(2);
    expect(tasksDueOn(byDate, '2026-02-03')).toEqual([]);
    expect(undatedTaskCount(tasks)).toBe(1);
  });
});

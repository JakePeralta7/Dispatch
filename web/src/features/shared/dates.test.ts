import { describe, expect, it } from 'vitest';
import { addDaysISO, formatDateTime, formatLocalDate } from './dates';

describe('addDaysISO', () => {
  it('crosses month and year boundaries', () => {
    expect(addDaysISO('2026-12-30', 7)).toBe('2027-01-06');
    expect(addDaysISO('2026-03-10', 0)).toBe('2026-03-10');
  });
  it('handles leap days, month ends and negative offsets', () => {
    expect(addDaysISO('2024-02-28', 1)).toBe('2024-02-29');
    expect(addDaysISO('2026-01-31', 1)).toBe('2026-02-01');
    expect(addDaysISO('2026-03-01', -1)).toBe('2026-02-28');
  });
});

describe('formatDateTime / formatLocalDate', () => {
  it('characterizes the native local formatting', () => {
    const iso = '2026-03-05T12:34:56Z';
    expect(formatDateTime(iso)).toBe(new Date(iso).toLocaleString());
    expect(formatLocalDate(iso)).toBe(new Date(iso).toLocaleDateString());
  });
  it('returns invalid input unchanged', () => {
    expect(formatDateTime('not-a-date')).toBe('not-a-date');
    expect(formatLocalDate('not-a-date')).toBe('not-a-date');
  });
});

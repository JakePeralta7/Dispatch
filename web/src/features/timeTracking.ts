/**
 * Time tracking UI vocabulary and helpers (EAB-101).
 *
 * Pure functions only (no hooks imports): durations, ISO week math,
 * timesheet labels and day grouping shared by the task panel, the timesheets
 * page and the dashboard time widget.
 */

import type { TimeEntryRead, TimesheetStatus } from '../api/types';
import { addDaysISO, formatISODate, localTodayISO } from './shared/dates';

export const TIMESHEET_STATUSES: readonly TimesheetStatus[] = [
  'draft',
  'submitted',
  'approved',
  'rejected',
];

export const TIMESHEET_STATUS_LABELS: Record<TimesheetStatus, string> = {
  draft: 'Draft',
  submitted: 'Submitted',
  approved: 'Approved',
  rejected: 'Changes requested',
};

/** Compact tracked duration: "45m", "1h 5m", "2h"; negative/null => "0m". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds <= 0) {
    return '0m';
  }
  const totalMinutes = Math.floor(seconds / 60);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  if (hours > 0) {
    return minutes > 0 ? hours + 'h ' + minutes + 'm' : hours + 'h';
  }
  if (totalMinutes === 0) return '<1m';
  return totalMinutes + 'm';
}

/** Timer clock: HH:MM:SS with hours unbounded. */
export function formatTimer(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const rest = safe % 60;
  const pad = (value: number) => String(value).padStart(2, '0');
  return pad(hours) + ':' + pad(minutes) + ':' + pad(rest);
}

/** Hours with two decimals for dashboards: "1.50h". */
export function formatHours(seconds: number | null | undefined): string {
  const safe = seconds === null || seconds === undefined || seconds < 0 ? 0 : seconds;
  return (safe / 3600).toFixed(2) + 'h';
}

/** Monday of the ISO week containing a YYYY-MM-DD date (UTC arithmetic). */
export function mondayOfISO(isoDate: string): string {
  const [yearText, monthText, dayText] = isoDate.split('-');
  const date = new Date(Date.UTC(Number(yearText), Number(monthText) - 1, Number(dayText)));
  const weekday = date.getUTCDay(); // 0=Sun..6=Sat
  const offset = weekday === 0 ? -6 : 1 - weekday;
  date.setUTCDate(date.getUTCDate() + offset);
  const y = date.getUTCFullYear();
  const m = String(date.getUTCMonth() + 1).padStart(2, '0');
  const d = String(date.getUTCDate()).padStart(2, '0');
  return y + '-' + m + '-' + d;
}

/** Monday of the current local week. */
export function currentWeekStart(now: Date = new Date()): string {
  return mondayOfISO(localTodayISO(now));
}

export function isMondayISO(isoDate: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(isoDate) && mondayOfISO(isoDate) === isoDate;
}

export function weekRangeLabel(weekStart: string): string {
  return formatISODate(weekStart) + ' - ' + formatISODate(addDaysISO(weekStart, 6));
}

export interface EntryDayGroup {
  date: string;
  totalSeconds: number;
  entries: TimeEntryRead[];
}

/** Group entries by work_date ascending, summing completed durations. */
export function groupEntriesByDate(entries: readonly TimeEntryRead[]): EntryDayGroup[] {
  const byDate = new Map<string, TimeEntryRead[]>();
  for (const entry of entries) {
    const list = byDate.get(entry.work_date) ?? [];
    list.push(entry);
    byDate.set(entry.work_date, list);
  }
  return [...byDate.entries()]
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([date, dayEntries]) => ({
      date,
      totalSeconds: dayEntries.reduce((sum, entry) => sum + (entry.duration_seconds ?? 0), 0),
      entries: dayEntries,
    }));
}

/** Whether a session user may edit/delete an entry in a task they can see. */
export function canManageEntry(
  entry: TimeEntryRead,
  meId: number | null,
  myRole: string | null,
): boolean {
  if (myRole === 'viewer') return false;
  if (meId !== null && entry.user_id === meId) return true;
  return myRole === 'admin' || myRole === 'owner';
}

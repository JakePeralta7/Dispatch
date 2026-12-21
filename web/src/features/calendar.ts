/**
 * Calendar math for the project calendar view (EAB-83).
 *
 * Dates are ISO date-only strings (YYYY-MM-DD) throughout; arithmetic runs
 * in UTC so a DST shift can never skip or repeat a day. Weeks start on
 * Monday. The month grid is always six weeks (42 days) so its height does
 * not jump between months.
 */

import type { TaskRead } from '../api/types';

export interface CalendarRange {
  /** First visible day (inclusive). */
  start: string;
  /** Last visible day (inclusive). */
  end: string;
  days: string[];
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

/** Strict ISO date parse (returns null for impossible dates like 2026-02-30). */
export function parseISODate(value: string | null | undefined): string | null {
  if (typeof value !== 'string' || !ISO_DATE.test(value)) return null;
  const parsed = new Date(`${value}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return null;
  return parsed.toISOString().slice(0, 10) === value ? value : null;
}

/** Today in the browser's local zone (the same "today" the filters use). */
export function todayISO(now: Date = new Date()): string {
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function asUTC(iso: string): Date {
  return new Date(`${iso}T00:00:00Z`);
}

export function toISODate(date: Date): string {
  return date.toISOString().slice(0, 10);
}

export function addDaysISO(iso: string, days: number): string {
  const date = asUTC(iso);
  date.setUTCDate(date.getUTCDate() + days);
  return toISODate(date);
}

/** 0 for Monday through 6 for Sunday. */
export function weekdayIndex(iso: string): number {
  return (asUTC(iso).getUTCDay() + 6) % 7;
}

/** The Monday of the week containing `iso`. */
export function startOfWeekISO(iso: string): string {
  return addDaysISO(iso, -weekdayIndex(iso));
}

function rangeList(start: string, length: number): CalendarRange {
  const days = Array.from({ length }, (_, index) => addDaysISO(start, index));
  return { start: days[0] ?? start, end: days[days.length - 1] ?? start, days };
}

/** Six Monday-aligned weeks covering the anchor's month. */
export function monthRange(anchor: string): CalendarRange {
  const first = `${anchor.slice(0, 7)}-01`;
  return rangeList(startOfWeekISO(first), 42);
}

/** The Monday-to-Sunday week containing the anchor. */
export function weekRange(anchor: string): CalendarRange {
  return rangeList(startOfWeekISO(anchor), 7);
}

export function calendarRange(mode: 'month' | 'week', anchor: string): CalendarRange {
  return mode === 'month' ? monthRange(anchor) : weekRange(anchor);
}

/** Shift the anchor by one period (a month keeps its day, clamped by JS). */
export function shiftAnchor(mode: 'month' | 'week', anchor: string, direction: -1 | 1): string {
  if (mode === 'week') return addDaysISO(anchor, 7 * direction);
  const date = asUTC(anchor);
  const targetMonth = date.getUTCMonth() + direction;
  const firstOfTarget = new Date(Date.UTC(date.getUTCFullYear(), targetMonth, 1));
  const lastDay = new Date(
    Date.UTC(firstOfTarget.getUTCFullYear(), firstOfTarget.getUTCMonth() + 1, 0),
  ).getUTCDate();
  firstOfTarget.setUTCDate(Math.min(date.getUTCDate(), lastDay));
  return toISODate(firstOfTarget);
}

export function monthLabel(anchor: string): string {
  return new Intl.DateTimeFormat('en', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(
    asUTC(anchor),
  );
}

export function weekLabel(anchor: string): string {
  const range = weekRange(anchor);
  const format = (iso: string) =>
    new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric', timeZone: 'UTC' }).format(
      asUTC(iso),
    );
  return `${format(range.start)} - ${format(range.end)}`;
}

export function periodLabel(mode: 'month' | 'week', anchor: string): string {
  return mode === 'month' ? monthLabel(anchor) : weekLabel(anchor);
}

/** Day-of-month number for the grid cell label. */
export function dayOfMonth(iso: string): number {
  return asUTC(iso).getUTCDate();
}

export function isWeekend(iso: string): boolean {
  return weekdayIndex(iso) >= 5;
}

export function isSameMonth(iso: string, anchor: string): boolean {
  return iso.slice(0, 7) === anchor.slice(0, 7);
}

/** Tasks keyed by due date (tasks without a due date are omitted). */
export function groupTasksByDueDate(tasks: readonly TaskRead[]): Map<string, TaskRead[]> {
  const byDate = new Map<string, TaskRead[]>();
  for (const task of tasks) {
    if (task.due_date === null) continue;
    const existing = byDate.get(task.due_date);
    if (existing) existing.push(task);
    else byDate.set(task.due_date, [task]);
  }
  return byDate;
}

/** Tasks without a due date never appear on the calendar; count them for a hint. */
export function undatedTaskCount(tasks: readonly TaskRead[]): number {
  return tasks.filter((task) => task.due_date === null).length;
}

export function tasksDueOn(
  byDate: ReadonlyMap<string, TaskRead[]>,
  iso: string,
): readonly TaskRead[] {
  return byDate.get(iso) ?? [];
}

export function anchorOrToday(raw: string | null): string {
  return parseISODate(raw) ?? todayISO();
}

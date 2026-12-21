/**
 * Timeline/Gantt geometry and scheduling helpers (EAB-95).
 *
 * Dates stay ISO date-only strings (YYYY-MM-DD) and every calculation runs in
 * UTC through the shared `addDaysISO` helper, so a DST shift can never move a
 * bar by a day. A task is drawn from `start_date` to `due_date` (inclusive);
 * a task with only one of the two renders a one-day bar anchored on that date,
 * a milestone renders a marker on its due date, and a task with neither date
 * is "undated": it is listed beside the chart instead of silently vanishing.
 *
 * Bars are positioned in pixels from the range start at a per-zoom scale, so
 * the axis, the today marker, bars and dependency arrows all share one
 * coordinate system. The component adds interaction; this module is pure and
 * unit-testable.
 */

import type { ProjectCustomFieldRead, TaskRead } from '../api/types';
import { startOfWeekISO } from './calendar';
import { groupTasks } from './saved-views';
import { addDaysISO, localTodayISO } from './shared/dates';

export const TIMELINE_ZOOMS = ['day', 'week', 'month'] as const;
export type TimelineZoom = (typeof TIMELINE_ZOOMS)[number];

export const TIMELINE_ZOOM_LABELS: Record<TimelineZoom, string> = {
  day: 'Day',
  week: 'Week',
  month: 'Month',
};

/** Pixels per day at each zoom; bars, ticks and drag maths share this scale. */
export const PX_PER_DAY: Record<TimelineZoom, number> = { day: 36, week: 12, month: 4 };

/** Days in the anchor window; dated tasks can extend the range either way. */
const WINDOW_DAYS: Record<TimelineZoom, number> = { day: 28, week: 112, month: 365 };

/** How far the previous/next buttons jump. */
const PAGE_DAYS: Record<TimelineZoom, number> = { day: 14, week: 56, month: 182 };

export function isTimelineZoom(value: unknown): value is TimelineZoom {
  return TIMELINE_ZOOMS.some((zoom) => zoom === value);
}

/** Parse `?zoom=`; unknown or absent values fall back to the week scale. */
export function parseTimelineZoom(raw: string | null): TimelineZoom {
  return isTimelineZoom(raw) ? raw : 'week';
}

// --- date maths ----------------------------------------------------------------

const DAY_MS = 86_400_000;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function utcMs(iso: string): number {
  return Date.parse(`${iso}T00:00:00Z`);
}

/** Whole days from `from` to `to` (negative when `to` is earlier). */
export function daysBetween(from: string, to: string): number {
  return Math.round((utcMs(to) - utcMs(from)) / DAY_MS);
}

/** Strict ISO date parse (rejects impossible dates like 2026-02-30). */
export function isValidISODate(value: string | null | undefined): value is string {
  if (typeof value !== 'string' || !ISO_DATE.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

/** Parse `?date=` (shared with the calendar); invalid input means today. */
export function timelineAnchorOrToday(raw: string | null): string {
  return isValidISODate(raw) ? raw : localTodayISO();
}

export function shiftTimelineAnchor(zoom: TimelineZoom, anchor: string, direction: -1 | 1): string {
  return addDaysISO(anchor, PAGE_DAYS[zoom] * direction);
}

/** The Monday-aligned anchor window for one zoom level. */
export function timelineWindow(zoom: TimelineZoom, anchor: string): { start: string; end: string } {
  const start = startOfWeekISO(anchor);
  return { start, end: addDaysISO(start, WINDOW_DAYS[zoom] - 1) };
}

// --- range and bars ------------------------------------------------------------

export interface TimelineRange {
  /** First day shown (inclusive). */
  start: string;
  /** Last day shown (inclusive). */
  end: string;
  days: number;
  /** Chart width in pixels (days * pxPerDay). */
  width: number;
}

/**
 * The anchor window extended to cover every dated task, plus padding. Undated
 * tasks never widen it (they are listed separately).
 */
export function computeTimelineRange(
  tasks: readonly TaskRead[],
  zoom: TimelineZoom,
  anchor: string,
  paddingDays = 3,
): TimelineRange {
  const window = timelineWindow(zoom, anchor);
  let start = window.start;
  let end = window.end;
  for (const task of tasks) {
    const span = taskDateSpan(task);
    if (span === null) continue;
    if (span.start < start) start = span.start;
    if (span.end > end) end = span.end;
  }
  start = addDaysISO(start, -paddingDays);
  end = addDaysISO(end, paddingDays);
  const days = daysBetween(start, end) + 1;
  return { start, end, days, width: days * PX_PER_DAY[zoom] };
}

export interface DateSpan {
  start: string;
  end: string;
}

/** A task's drawn span (min/max of its dates), or null when it has none. */
export function taskDateSpan(task: TaskRead): DateSpan | null {
  if (task.start_date === null && task.due_date === null) return null;
  const first = task.start_date ?? task.due_date;
  const last = task.due_date ?? task.start_date;
  if (first === null || last === null) return null;
  return first <= last ? { start: first, end: last } : { start: last, end: first };
}

export type TimelineBarKind = 'bar' | 'milestone' | 'due-only' | 'start-only';

export interface TimelineBar extends DateSpan {
  task: TaskRead;
  /** Pixels from the range start to the bar's left edge. */
  left: number;
  /** Bar width in pixels (0 for a milestone marker). */
  width: number;
  /** Inclusive length in days (1 for a single-day bar). */
  durationDays: number;
  kind: TimelineBarKind;
}

/** Position one task, or null when it is undated. */
export function taskBar(
  task: TaskRead,
  rangeStart: string,
  zoom: TimelineZoom,
): TimelineBar | null {
  const span = taskDateSpan(task);
  if (span === null) return null;
  const pxPerDay = PX_PER_DAY[zoom];
  const durationDays = daysBetween(span.start, span.end) + 1;
  const kind: TimelineBarKind = task.is_milestone
    ? 'milestone'
    : task.start_date === null
      ? 'due-only'
      : task.due_date === null
        ? 'start-only'
        : 'bar';
  if (kind === 'milestone') {
    // A milestone is a checkpoint on its due date (the span only feeds the
    // duration/label), so an earlier start can never drag the marker off it.
    const anchorDate = task.due_date ?? span.start;
    return {
      task,
      start: span.start,
      end: span.end,
      left: daysBetween(rangeStart, anchorDate) * pxPerDay + pxPerDay / 2,
      width: 0,
      durationDays,
      kind,
    };
  }
  return {
    task,
    start: span.start,
    end: span.end,
    left: daysBetween(rangeStart, span.start) * pxPerDay,
    width: durationDays * pxPerDay,
    durationDays,
    kind,
  };
}

/** Round a horizontal pointer delta to whole days at the current zoom. */
export function daysDelta(pixels: number, zoom: TimelineZoom): number {
  return Math.round(pixels / PX_PER_DAY[zoom]);
}

// --- drag / resize persistence plan ---------------------------------------------

export interface TaskDatePatch {
  start_date?: string | null;
  due_date?: string | null;
}

export type TimelineDragMode = 'move' | 'start' | 'end';

/**
 * The date patch a drag or resize would persist, or null when nothing would
 * change. Resizing is clamped to the other date so a bar can never invert; a
 * due-only task grows a start date when its left handle moves. Milestones only
 * move (their due date is the checkpoint), whatever handle was grabbed.
 */
export function shiftTaskDates(
  task: TaskRead,
  deltaDays: number,
  mode: TimelineDragMode = 'move',
): TaskDatePatch | null {
  if (deltaDays === 0) return null;
  const { start_date: start, due_date: due } = task;
  if (task.is_milestone) {
    const base = due ?? start;
    if (base === null) return null;
    const next = addDaysISO(base, deltaDays);
    return next === due ? null : { due_date: next };
  }
  if (mode === 'move') {
    if (start === null && due === null) return null;
    const patch: TaskDatePatch = {};
    if (start !== null) patch.start_date = addDaysISO(start, deltaDays);
    if (due !== null) patch.due_date = addDaysISO(due, deltaDays);
    return patch;
  }
  if (mode === 'start') {
    const base = start ?? due;
    if (base === null) return null;
    let next = addDaysISO(base, deltaDays);
    if (due !== null && next > due) next = due;
    return next === start ? null : { start_date: next };
  }
  const base = due ?? start;
  if (base === null) return null;
  let next = addDaysISO(base, deltaDays);
  if (start !== null && next < start) next = start;
  return next === due ? null : { due_date: next };
}

// --- axis ----------------------------------------------------------------------

export interface TimelineTick {
  date: string;
  /** Pixels from the range start. */
  x: number;
  label: string;
  /** Month/week boundaries get a stronger gridline. */
  major: boolean;
}

function formatUTC(iso: string, options: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat('en', { ...options, timeZone: 'UTC' }).format(
    new Date(`${iso}T00:00:00Z`),
  );
}

function addMonthsISO(iso: string, months: number): string {
  const [year, month] = iso.split('-').map(Number);
  const date = new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1 + months, 1));
  return date.toISOString().slice(0, 10);
}

/** Axis ticks for the visible range at one zoom. */
export function axisTicks(
  zoom: TimelineZoom,
  rangeStart: string,
  rangeEnd: string,
  pxPerDay: number = PX_PER_DAY[zoom],
): TimelineTick[] {
  const ticks: TimelineTick[] = [];
  const push = (date: string, label: string, major: boolean) => {
    if (date < rangeStart) return;
    ticks.push({ date, x: daysBetween(rangeStart, date) * pxPerDay, label, major });
  };
  if (zoom === 'month') {
    let cursor = `${rangeStart.slice(0, 7)}-01`;
    while (cursor <= rangeEnd) {
      push(cursor, formatUTC(cursor, { month: 'short', year: 'numeric' }), true);
      cursor = addMonthsISO(cursor, 1);
    }
    return ticks;
  }
  if (zoom === 'week') {
    let cursor = startOfWeekISO(rangeStart);
    while (cursor <= rangeEnd) {
      push(
        cursor,
        formatUTC(cursor, { month: 'short', day: 'numeric' }),
        cursor.slice(8, 10) <= '07',
      );
      cursor = addDaysISO(cursor, 7);
    }
    return ticks;
  }
  let cursor = rangeStart;
  while (cursor <= rangeEnd) {
    const day = Number(cursor.slice(8, 10));
    push(
      cursor,
      day === 1 ? formatUTC(cursor, { month: 'short', day: 'numeric' }) : String(day),
      day === 1,
    );
    cursor = addDaysISO(cursor, 1);
  }
  return ticks;
}

/** "Jan 5 - Feb 2, 2026" style label for the visible range. */
export function timelinePeriodLabel(rangeStart: string, rangeEnd: string): string {
  // Repeat the year on the start only when the range crosses a year boundary,
  // so "Dec 20, 2025 - Jan 10, 2026" never reads as one year.
  const sameYear = rangeStart.slice(0, 4) === rangeEnd.slice(0, 4);
  const start = formatUTC(
    rangeStart,
    sameYear
      ? { month: 'short', day: 'numeric' }
      : { month: 'short', day: 'numeric', year: 'numeric' },
  );
  const end = formatUTC(rangeEnd, { month: 'short', day: 'numeric', year: 'numeric' });
  return `${start} - ${end}`;
}

// --- rows and grouping ---------------------------------------------------------

export type TimelineRow =
  { kind: 'group'; key: string; label: string; count: number } | { kind: 'task'; task: TaskRead };

/**
 * Flatten tasks into lane rows. With a grouping key each group header precedes
 * its tasks (the server already ordered rows by the same key); an ungrouped
 * timeline is one flat lane list. A grouping key that yields no groups (for
 * example a disabled custom field) falls back to the flat list instead of
 * rendering an empty chart.
 */
export function timelineRows(
  tasks: readonly TaskRead[],
  groupBy: string | null,
  fields: readonly ProjectCustomFieldRead[] = [],
): TimelineRow[] {
  const flat = (): TimelineRow[] => tasks.map((task) => ({ kind: 'task', task }));
  if (groupBy === null) return flat();
  const groups = groupTasks(tasks, groupBy, fields);
  if (groups.length === 0) return flat();
  return groups.flatMap((group) => [
    { kind: 'group' as const, key: group.key, label: group.label, count: group.tasks.length },
    ...group.tasks.map((task) => ({ kind: 'task' as const, task })),
  ]);
}

// --- dependencies and critical path --------------------------------------------

export interface DependencyEdge {
  blockerId: number;
  blockedId: number;
  /** Stable key for React and critical-path lookups. */
  key: string;
}

/**
 * Directed blocker -> blocked edges among the loaded tasks. The server sends
 * both directions on every task; using only `blocked_by_task_ids` keeps each
 * edge once, and edges to tasks outside the page are dropped.
 */
export function dependencyEdges(tasks: readonly TaskRead[]): DependencyEdge[] {
  const ids = new Set(tasks.map((task) => task.id));
  const edges = new Map<string, DependencyEdge>();
  for (const task of tasks) {
    for (const blockerId of task.blocked_by_task_ids ?? []) {
      if (blockerId === task.id || !ids.has(blockerId)) continue;
      const key = `${blockerId}->${task.id}`;
      edges.set(key, { blockerId, blockedId: task.id, key });
    }
  }
  return [...edges.values()];
}

export interface CriticalPathResult {
  taskIds: Set<number>;
  edgeKeys: Set<string>;
}

/**
 * The longest duration chain through the dependency graph (Kahn's algorithm,
 * so a legacy cycle is skipped rather than looping). Durations are inclusive
 * calendar days of each task's bar (milestones count one day); undated tasks
 * are excluded because they have no position on the chart.
 */
export function criticalPath(
  tasks: readonly TaskRead[],
  edges: readonly DependencyEdge[],
): CriticalPathResult {
  const dated = tasks.filter((task) => taskDateSpan(task) !== null);
  const duration = new Map<number, number>();
  for (const task of dated) {
    const span = taskDateSpan(task);
    duration.set(task.id, span === null ? 1 : Math.max(1, daysBetween(span.start, span.end) + 1));
  }
  const known = new Set(duration.keys());
  const usable = edges.filter((edge) => known.has(edge.blockerId) && known.has(edge.blockedId));
  if (usable.length === 0) return { taskIds: new Set(), edgeKeys: new Set() };

  const outgoing = new Map<number, DependencyEdge[]>();
  const indegree = new Map<number, number>();
  for (const id of known) indegree.set(id, 0);
  for (const edge of usable) {
    outgoing.set(edge.blockerId, [...(outgoing.get(edge.blockerId) ?? []), edge]);
    indegree.set(edge.blockedId, (indegree.get(edge.blockedId) ?? 0) + 1);
  }
  const distance = new Map<number, number>();
  const previousTask = new Map<number, number>();
  const previousEdge = new Map<number, string>();
  for (const id of known) distance.set(id, duration.get(id) ?? 1);
  const queue = [...known].filter((id) => (indegree.get(id) ?? 0) === 0);
  while (queue.length > 0) {
    const current = queue.shift();
    if (current === undefined) break;
    for (const edge of outgoing.get(current) ?? []) {
      const candidate = (distance.get(current) ?? 0) + (duration.get(edge.blockedId) ?? 1);
      if (candidate > (distance.get(edge.blockedId) ?? 0)) {
        distance.set(edge.blockedId, candidate);
        previousTask.set(edge.blockedId, current);
        previousEdge.set(edge.blockedId, edge.key);
      }
      const remaining = (indegree.get(edge.blockedId) ?? 1) - 1;
      indegree.set(edge.blockedId, remaining);
      if (remaining === 0) queue.push(edge.blockedId);
    }
  }
  let end: number | null = null;
  for (const [id, value] of distance) {
    if (end === null || value > (distance.get(end) ?? 0)) end = id;
  }
  const taskIds = new Set<number>();
  const edgeKeys = new Set<string>();
  let cursor = end;
  while (cursor !== null && cursor !== undefined) {
    taskIds.add(cursor);
    const edgeKey = previousEdge.get(cursor);
    if (edgeKey !== undefined) edgeKeys.add(edgeKey);
    cursor = previousTask.get(cursor) ?? null;
  }
  return { taskIds, edgeKeys };
}

// --- undated tasks and accessibility -------------------------------------------

/** Tasks with neither date: they cannot be placed and are listed separately. */
export function undatedTasks(tasks: readonly TaskRead[]): TaskRead[] {
  return tasks.filter((task) => task.start_date === null && task.due_date === null);
}

/** Tasks with exactly one date (a one-day bar with a hinted half-span). */
export function oneDateOnlyTasks(tasks: readonly TaskRead[]): TaskRead[] {
  return tasks.filter(
    (task) => !task.is_milestone && (task.start_date === null) !== (task.due_date === null),
  );
}

/** Screen-reader label for a bar: dates, span, milestone and dependency state. */
export function taskBarLabel(task: TaskRead): string {
  const parts = [`${task.key}: ${task.title}`];
  if (task.is_milestone) {
    parts.push(
      task.due_date === null ? 'milestone without a due date' : `milestone due ${task.due_date}`,
    );
  } else if (task.start_date !== null && task.due_date !== null) {
    parts.push(`${task.start_date} to ${task.due_date}`);
  } else if (task.due_date !== null) {
    parts.push(`due ${task.due_date}`);
  } else if (task.start_date !== null) {
    parts.push(`starts ${task.start_date}`);
  } else {
    parts.push('no start or due date');
  }
  if (task.is_blocked) parts.push('blocked');
  if ((task.blocked_by_count ?? 0) > 0) {
    parts.push(`blocked by ${task.blocked_by_count} task${task.blocked_by_count === 1 ? '' : 's'}`);
  }
  if ((task.blocks_count ?? 0) > 0) {
    parts.push(`blocks ${task.blocks_count} task${task.blocks_count === 1 ? '' : 's'}`);
  }
  return parts.join(', ');
}

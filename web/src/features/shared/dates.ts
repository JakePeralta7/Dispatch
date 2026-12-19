/** Local-date helpers. due_date values are YYYY-MM-DD calendar dates. */

export function localTodayISO(now: Date = new Date()): string {
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

export function isOverdueDate(dueDate: string | null, todayISO: string = localTodayISO()): boolean {
  return dueDate !== null && dueDate < todayISO;
}

/** Add days to a YYYY-MM-DD date using UTC arithmetic (no DST edge). */
export function addDaysISO(isoDate: string, days: number): string {
  const [yearText, monthText, dayText] = isoDate.split('-');
  const year = Number(yearText);
  const month = Number(monthText);
  const day = Number(dayText);
  const date = new Date(Date.UTC(year, month - 1, day));
  date.setUTCDate(date.getUTCDate() + days);
  const y = date.getUTCFullYear();
  const m = String(date.getUTCMonth() + 1).padStart(2, '0');
  const d = String(date.getUTCDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

/** Local date+time for a timestamp; invalid input is returned as-is. */
export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

/** Local calendar date for a timestamp; invalid input is returned as-is. */
export function formatLocalDate(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleDateString();
}

/** Compact relative time ("just now", "5m ago", "3d ago") for timelines. */
export function formatRelativeTime(iso: string, now: Date = new Date()): string {
  const diffSeconds = Math.floor((now.getTime() - new Date(iso).getTime()) / 1000);
  if (diffSeconds < 60) return 'just now';
  const minutes = Math.floor(diffSeconds / 60);
  if (minutes < 60) return String(minutes) + 'm ago';
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return String(hours) + 'h ago';
  const days = Math.floor(hours / 24);
  if (days < 30) return String(days) + 'd ago';
  return formatISODate(iso.slice(0, 10));
}

/** Render a YYYY-MM-DD date as e.g. "Mar 5, 2026" without timezone drift. */
export function formatISODate(isoDate: string): string {
  const [yearText, monthText, dayText] = isoDate.split('-');
  const date = new Date(Date.UTC(Number(yearText), Number(monthText) - 1, Number(dayText)));
  return date.toLocaleDateString('en-US', {
    timeZone: 'UTC',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });
}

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

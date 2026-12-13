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

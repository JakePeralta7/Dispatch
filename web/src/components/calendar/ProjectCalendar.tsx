import { Badge, Button, Dialog, EmptyState, ErrorState, Input, Skeleton, Tabs } from '@ui';
import { CalendarDays, ChevronLeft, ChevronRight } from 'lucide-react';
import { type DragEvent, type FormEvent, useEffect, useMemo, useState } from 'react';
import type { TaskRead } from '../../api/types';
import {
  calendarRange,
  dayOfMonth,
  groupTasksByDueDate,
  isSameMonth,
  isWeekend,
  periodLabel,
  shiftAnchor,
  tasksDueOn,
  todayISO,
  undatedTaskCount,
  weekRange,
} from '../../features/calendar';
import { localTodayISO } from '../../features/shared/dates';

/**
 * Project calendar (EAB-83): month and week layouts of tasks by due date.
 *
 * Dragging a task onto another day reschedules it optimistically; the write
 * is the normal version-checked task PATCH, so a concurrent edit rejects with
 * a 409 that the page surfaces without losing the user's place. Every drag
 * target also has a keyboard path: the calendar button on each task opens a
 * date dialog. Below `md` the grid becomes a day-by-day agenda.
 */
export interface ProjectCalendarProps {
  tasks: readonly TaskRead[];
  loading: boolean;
  error?: unknown;
  onRetry?: () => void;
  mode: 'month' | 'week';
  /** Any ISO date inside the displayed period. */
  anchor: string;
  onModeChange: (mode: 'month' | 'week') => void;
  onAnchorChange: (anchor: string) => void;
  onOpenTask: (task: TaskRead) => void;
  canReschedule: boolean;
  /** Resolves when the server accepted the move; rejects on conflict/error. */
  onReschedule: (task: TaskRead, dueDate: string) => Promise<void>;
  rescheduleError?: string | null;
  onDismissRescheduleError?: () => void;
}

const WEEKDAY_LABELS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const MONTH_TASK_LIMIT = 3;

function shortTaskLabel(task: TaskRead): string {
  return `${task.key} ${task.title}`;
}

export function ProjectCalendar({
  tasks,
  loading,
  error,
  onRetry,
  mode,
  anchor,
  onModeChange,
  onAnchorChange,
  onOpenTask,
  canReschedule,
  onReschedule,
  rescheduleError = null,
  onDismissRescheduleError,
}: ProjectCalendarProps) {
  const [dragOver, setDragOver] = useState<string | null>(null);
  // An optimistic move remembers the due date it started from: once the
  // refetched task reports anything else, the server has spoken and the
  // overlay is dropped (never masking a later edit or realtime update).
  const [optimisticDates, setOptimisticDates] = useState<
    Record<number, { date: string; previous: string | null }>
  >({});
  const [pendingTaskId, setPendingTaskId] = useState<number | null>(null);
  const [pendingSnapshot, setPendingSnapshot] = useState<TaskRead | null>(null);
  const [pendingDate, setPendingDate] = useState('');
  const [saving, setSaving] = useState(false);
  const today = localTodayISO();

  // Derive the dialog target from the live tasks prop so a retry after a
  // version conflict sends the refreshed version, not the stale snapshot.
  const pendingTask = useMemo(() => {
    if (pendingTaskId === null) return null;
    return tasks.find((task) => task.id === pendingTaskId) ?? pendingSnapshot;
  }, [pendingSnapshot, pendingTaskId, tasks]);

  useEffect(() => {
    setOptimisticDates((previous) => {
      let changed = false;
      const next = { ...previous };
      for (const [rawId, entry] of Object.entries(previous)) {
        const task = tasks.find((candidate) => candidate.id === Number(rawId));
        if (task !== undefined && task.due_date !== entry.previous) {
          delete next[Number(rawId)];
          changed = true;
        }
      }
      return changed ? next : previous;
    });
  }, [tasks]);

  const effectiveTasks = useMemo(
    () =>
      tasks.map((task) => {
        const override = optimisticDates[task.id];
        return override === undefined ? task : { ...task, due_date: override.date };
      }),
    [optimisticDates, tasks],
  );
  const byDate = useMemo(() => groupTasksByDueDate(effectiveTasks), [effectiveTasks]);
  const range = calendarRange(mode, anchor);
  const undated = undatedTaskCount(tasks);

  const reschedule = async (task: TaskRead, dueDate: string) => {
    setOptimisticDates((previous) => ({
      ...previous,
      [task.id]: { date: dueDate, previous: task.due_date },
    }));
    try {
      await onReschedule(task, dueDate);
    } catch (error) {
      setOptimisticDates((previous) => {
        const next = { ...previous };
        delete next[task.id];
        return next;
      });
      throw error;
    }
  };

  const handleDrop = (event: DragEvent, day: string) => {
    event.preventDefault();
    setDragOver(null);
    if (!canReschedule) return;
    const taskId = Number(event.dataTransfer.getData('text/plain'));
    const task = tasks.find((candidate) => candidate.id === taskId);
    if (task === undefined || task.due_date === day) return;
    void reschedule(task, day).catch(() => {
      // The page owns the error message (conflict panel/toast).
    });
  };

  const openReschedule = (task: TaskRead) => {
    onDismissRescheduleError?.();
    setPendingTaskId(task.id);
    setPendingSnapshot(task);
    setPendingDate(task.due_date ?? anchor);
  };

  const submitReschedule = async (event: FormEvent) => {
    event.preventDefault();
    if (pendingTask === null) return;
    setSaving(true);
    try {
      await reschedule(pendingTask, pendingDate);
      setPendingTaskId(null);
      setPendingSnapshot(null);
    } catch {
      // Keep the dialog open with the date so the user can retry.
    } finally {
      setSaving(false);
    }
  };

  const renderChip = (task: TaskRead, surface: 'grid' | 'agenda' = 'grid') => (
    <li key={task.id} className="group flex items-center gap-1">
      <button
        type="button"
        data-testid={`${surface === 'grid' ? 'calendar' : 'agenda'}-task-${task.id}`}
        draggable={canReschedule}
        onDragStart={(event) => {
          event.dataTransfer.setData('text/plain', String(task.id));
          event.dataTransfer.effectAllowed = 'move';
        }}
        onClick={() => onOpenTask(task)}
        aria-label={`Open task ${shortTaskLabel(task)}`}
        className="min-w-0 flex-1 truncate rounded px-1 py-0.5 text-start text-caption hover:bg-bg-muted focus-ring touch-target"
        title={shortTaskLabel(task)}
      >
        <span className="font-medium text-fg">{task.key}</span> {task.title}
      </button>
      {canReschedule ? (
        <button
          type="button"
          data-testid={`${surface === 'grid' ? 'calendar' : 'agenda'}-reschedule-${task.id}`}
          aria-label={`Reschedule ${task.key}`}
          onClick={() => openReschedule(task)}
          className="rounded p-1 text-fg-muted hover:bg-bg-muted hover:text-fg focus-ring touch-target"
        >
          <CalendarDays size={12} aria-hidden="true" />
        </button>
      ) : null}
    </li>
  );

  const dayCellClass = (day: string) =>
    [
      'align-top border border-border p-1.5 transition-colors',
      isSameMonth(day, anchor) ? 'bg-bg-surface' : 'bg-bg-muted/40 text-fg-muted',
      isWeekend(day) ? 'bg-bg-muted/20' : '',
      dragOver === day ? 'ring-2 ring-accent-500' : '',
    ]
      .filter(Boolean)
      .join(' ');

  const renderDayCell = (day: string, options: { limit?: number } = {}) => {
    const dayTasks = tasksDueOn(byDate, day);
    const limit = options.limit ?? Number.POSITIVE_INFINITY;
    const visible = dayTasks.slice(0, limit);
    const hidden = dayTasks.length - visible.length;
    return (
      <td
        key={day}
        data-testid={`calendar-day-${day}`}
        aria-label={`${day}: ${dayTasks.length} task(s) due`}
        onDragOver={(event) => {
          if (!canReschedule) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = 'move';
          setDragOver(day);
        }}
        onDragLeave={() => setDragOver((current) => (current === day ? null : current))}
        onDrop={(event) => handleDrop(event, day)}
        className={dayCellClass(day)}
      >
        <div className="mb-1 flex items-center justify-between gap-1">
          <time
            dateTime={day}
            className={`inline-flex h-5 min-w-5 items-center justify-center rounded-full px-1 text-caption tabular-nums ${
              day === today ? 'bg-accent-500 font-semibold text-on-accent' : 'text-fg-muted'
            }`}
          >
            {dayOfMonth(day)}
          </time>
          {dayTasks.length > 0 ? (
            <span className="text-caption text-fg-muted" aria-hidden="true">
              {dayTasks.length}
            </span>
          ) : null}
        </div>
        <ul className="space-y-0.5">{visible.map((task) => renderChip(task))}</ul>
        {hidden > 0 ? <p className="mt-1 px-1 text-caption text-fg-muted">+{hidden} more</p> : null}
      </td>
    );
  };

  const renderAgenda = () => {
    const days =
      mode === 'month'
        ? range.days.filter((day) => (byDate.get(day) ?? []).length > 0)
        : range.days;
    if (days.length === 0) {
      return <p className="text-sm text-fg-muted">No tasks due in this period.</p>;
    }
    return (
      <ol className="space-y-3" data-testid="calendar-agenda">
        {days.map((day) => (
          <li key={day}>
            <h4 className="text-sm font-semibold text-fg">
              {new Intl.DateTimeFormat('en', {
                weekday: 'short',
                month: 'short',
                day: 'numeric',
                timeZone: 'UTC',
              }).format(new Date(`${day}T00:00:00Z`))}
            </h4>
            <ul className="mt-1 space-y-1">
              {tasksDueOn(byDate, day).map((task) => renderChip(task, 'agenda'))}
            </ul>
          </li>
        ))}
      </ol>
    );
  };

  const body = loading ? (
    <Skeleton lines={4} />
  ) : error != null ? (
    <ErrorState
      error={error}
      title="Unable to load the calendar"
      onRetry={onRetry === undefined ? undefined : () => onRetry()}
    />
  ) : tasks.length === 0 ? (
    <EmptyState
      title="No tasks to place on the calendar"
      description="Tasks appear on their due date; create or reschedule a task to see it here."
    />
  ) : (
    <>
      <div className="hidden md:block" data-testid="calendar-grid">
        {mode === 'month' ? (
          <table className="w-full table-fixed border-collapse">
            <caption className="sr-only">{periodLabel(mode, anchor)} tasks by due date</caption>
            <thead>
              <tr>
                {WEEKDAY_LABELS.map((label) => (
                  <th
                    key={label}
                    scope="col"
                    className="border border-border bg-bg-muted px-1.5 py-1 text-caption font-semibold text-fg-muted"
                  >
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Array.from({ length: range.days.length / 7 }, (_, week) => (
                <tr key={range.days[week * 7]}>
                  {range.days
                    .slice(week * 7, week * 7 + 7)
                    .map((day) => renderDayCell(day, { limit: MONTH_TASK_LIMIT }))}
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="grid grid-cols-7 gap-2">
            {weekRange(anchor).days.map((day) => (
              <section
                key={day}
                data-testid={`calendar-day-${day}`}
                aria-label={`${day}: ${tasksDueOn(byDate, day).length} task(s) due`}
                onDragOver={(event) => {
                  if (!canReschedule) return;
                  event.preventDefault();
                  event.dataTransfer.dropEffect = 'move';
                  setDragOver(day);
                }}
                onDragLeave={() => setDragOver((current) => (current === day ? null : current))}
                onDrop={(event) => handleDrop(event, day)}
                className={`min-h-40 rounded-md border border-border p-2 ${dragOver === day ? 'ring-2 ring-accent-500' : ''}`}
              >
                <h4 className="mb-1 flex items-center justify-between text-caption font-semibold text-fg-muted">
                  <time dateTime={day}>
                    {WEEKDAY_LABELS[(new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7]}{' '}
                    {dayOfMonth(day)}
                  </time>
                  {day === today ? <Badge variant="info">Today</Badge> : null}
                </h4>
                <ul className="space-y-1">
                  {tasksDueOn(byDate, day).map((task) => renderChip(task))}
                </ul>
              </section>
            ))}
          </div>
        )}
      </div>
      <div className="md:hidden" data-testid="calendar-agenda-wrapper">
        {renderAgenda()}
      </div>
    </>
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="icon"
            variant="secondary"
            aria-label="Previous period"
            onClick={() => onAnchorChange(shiftAnchor(mode, anchor, -1))}
          >
            <ChevronLeft size={16} aria-hidden="true" />
          </Button>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => onAnchorChange(todayISO())}
          >
            Today
          </Button>
          <Button
            type="button"
            size="icon"
            variant="secondary"
            aria-label="Next period"
            onClick={() => onAnchorChange(shiftAnchor(mode, anchor, 1))}
          >
            <ChevronRight size={16} aria-hidden="true" />
          </Button>
          <h3 aria-live="polite" className="text-base font-semibold text-fg">
            {periodLabel(mode, anchor)}
          </h3>
        </div>
        <Tabs
          tabs={[
            { id: 'month', label: 'Month' },
            { id: 'week', label: 'Week' },
          ]}
          activeTab={mode}
          onChange={(id) => onModeChange(id === 'week' ? 'week' : 'month')}
          variant="segmented"
          label="Calendar range"
        />
      </div>
      {canReschedule ? (
        <p className="text-caption text-fg-muted">
          Drag a task onto another day to reschedule it, or use the calendar button on a task.
        </p>
      ) : null}
      {undated > 0 ? (
        <p className="text-caption text-fg-muted">
          {undated} task{undated === 1 ? '' : 's'} without a due date {undated === 1 ? 'is' : 'are'}{' '}
          hidden; set a due date in the task detail to place {undated === 1 ? 'it' : 'them'}.
        </p>
      ) : null}
      {rescheduleError !== null ? (
        <p
          role="alert"
          className="rounded-md border border-danger-300 bg-danger-50 px-3 py-2 text-sm text-danger-800"
        >
          {rescheduleError}
        </p>
      ) : null}
      {body}
      <Dialog
        open={pendingTask !== null}
        onOpenChange={(open) => {
          if (!open) {
            setPendingTaskId(null);
            setPendingSnapshot(null);
          }
        }}
        title={pendingTask === null ? 'Reschedule task' : `Reschedule ${pendingTask.key}`}
        description="The new due date is saved with the task version you loaded, so a concurrent edit is rejected instead of overwritten."
      >
        <form className="space-y-4" onSubmit={submitReschedule} noValidate>
          <div className="space-y-1.5">
            <label
              htmlFor="calendar-reschedule-date"
              className="block text-label font-medium text-fg-muted"
            >
              New due date
            </label>
            <Input
              id="calendar-reschedule-date"
              type="date"
              value={pendingDate}
              onChange={(event) => setPendingDate(event.target.value)}
              required
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                setPendingTaskId(null);
                setPendingSnapshot(null);
              }}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={saving || pendingDate === ''}
              data-testid="calendar-reschedule-save"
            >
              {saving ? 'Saving…' : 'Save due date'}
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}

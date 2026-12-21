/** Task time tracking panel: timer, manual entries, totals vs estimate. */
import { Badge, Button, ConfirmDialog, Field, FormField, Input, Skeleton } from '@ui';
import { Pencil, Play, Square, Trash2 } from 'lucide-react';
import { type FormEvent, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { ApiError } from '../../api/client';
import { errorMessage } from '../../api/errors';
import {
  type TaskDetailRead,
  type TimeEntryPatchPayload,
  type TimeEntryRead,
  useCreateTimeEntry,
  useDeleteTimeEntry,
  useMe,
  useRunningTimer,
  useStartTimer,
  useStopTimeEntry,
  useStopTimer,
  useTaskTimeEntries,
  useTaskTimeSummary,
  useUpdateTimeEntry,
} from '../../api/hooks';
import { localTodayISO } from '../../features/shared/dates';
import { formatDuration, formatTimer } from '../../features/timeTracking';
import { TimeEntryEditDialog } from '../TimeEntryEditDialog';
import { Section } from './Section';

export interface TaskTimeTrackingProps {
  detail: TaskDetailRead;
  readOnly: boolean;
}

function ElapsedClock({ startedAt }: { startedAt: string }) {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const start = Date.parse(startedAt);
    const tick = () => setElapsed(Math.max(0, Math.floor((Date.now() - start) / 1000)));
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [startedAt]);
  return (
    <span role="timer" className="font-mono tabular-nums" aria-label="Timer elapsed">
      {formatTimer(elapsed)}
    </span>
  );
}

export function TaskTimeTracking({ detail, readOnly }: TaskTimeTrackingProps) {
  const me = useMe();
  const meId = me.data?.id ?? null;
  const [entriesLimit, setEntriesLimit] = useState(100);
  const entries = useTaskTimeEntries(detail.id, Math.min(500, entriesLimit + 1));
  const summary = useTaskTimeSummary(detail.id);
  const running = useRunningTimer();
  const createEntry = useCreateTimeEntry(detail.id);
  const updateEntry = useUpdateTimeEntry();
  const startTimer = useStartTimer(detail.id);
  const stopTimer = useStopTimer();
  const stopTimeEntry = useStopTimeEntry();
  const deleteEntry = useDeleteTimeEntry();
  const [workDate, setWorkDate] = useState(localTodayISO());
  const [minutes, setMinutes] = useState('30');
  const [description, setDescription] = useState('');
  const [billable, setBillable] = useState(true);
  const [deleteTarget, setDeleteTarget] = useState<TimeEntryRead | null>(null);
  const [editTarget, setEditTarget] = useState<TimeEntryRead | null>(null);

  const runningEntry = running.data?.entry ?? null;
  const runningHere = runningEntry !== null && runningEntry.task_id === detail.id;
  const itemRows = entries.data?.items ?? [];
  const visibleEntries = itemRows.slice(0, entriesLimit);
  const hasMoreEntries = itemRows.length > entriesLimit && entriesLimit < 500;

  const handleStart = () => {
    startTimer.mutate(
      { work_date: localTodayISO(), billable },
      {
        onSuccess: () => toast.success('Timer started'),
        onError: (error) => {
          const message =
            error instanceof ApiError && error.code === 'timer_running'
              ? 'A timer is already running; stop it first.'
              : errorMessage(error, 'Could not start the timer.');
          toast.error(message);
        },
      },
    );
  };

  const handleStopHere = () => {
    if (runningEntry === null) return;
    stopTimer.mutate(
      { version: runningEntry.version },
      {
        onSuccess: () => toast.success('Timer stopped'),
        onError: (error) => toast.error(errorMessage(error, 'Could not stop the timer.')),
      },
    );
  };

  const handleStopEntry = (entry: TimeEntryRead) => {
    stopTimeEntry.mutate(
      { entryId: entry.id, payload: { version: entry.version } },
      {
        onSuccess: () => toast.success('Timer stopped'),
        onError: (error) => toast.error(errorMessage(error, 'Could not stop the timer.')),
      },
    );
  };

  const handleManualSubmit = (event: FormEvent) => {
    event.preventDefault();
    const parsed = Number.parseInt(minutes, 10);
    if (!Number.isFinite(parsed) || parsed < 1 || parsed > 1440) {
      toast.error('Enter a duration between 1 and 1440 minutes.');
      return;
    }
    const trimmed = description.trim();
    createEntry.mutate(
      {
        work_date: workDate,
        duration_seconds: parsed * 60,
        billable,
        ...(trimmed === '' ? {} : { description: trimmed }),
      },
      {
        onSuccess: () => {
          setDescription('');
          toast.success('Time entry added');
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not add the time entry.')),
      },
    );
  };

  const handleEditSave = (payload: TimeEntryPatchPayload) => {
    if (editTarget === null) return;
    updateEntry.mutate(
      { entryId: editTarget.id, payload },
      {
        onSuccess: () => {
          setEditTarget(null);
          toast.success('Time entry updated');
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not update the time entry.')),
      },
    );
  };

  const totalSeconds = summary.data?.total_seconds ?? 0;
  const estimate = summary.data?.estimate ?? null;
  const estimateSeconds = summary.data?.estimate_seconds ?? null;
  const percent =
    estimateSeconds !== null && estimateSeconds > 0
      ? Math.min(100, Math.round((totalSeconds / estimateSeconds) * 100))
      : null;

  return (
    <Section title="Time tracking">
      {summary.isError ? (
        <p className="text-small text-danger-700">Could not load tracked time.</p>
      ) : summary.isLoading ? (
        <Skeleton lines={2} />
      ) : (
        <div className="space-y-2">
          <p className="text-small text-fg">
            <span className="font-medium tabular-nums">{formatDuration(totalSeconds)}</span> tracked
            {estimate !== null ? (
              <span className="text-fg-muted">
                {' '}
                of {estimate}h estimate ({summary.data?.entry_count ?? 0} entries)
              </span>
            ) : (
              <span className="text-fg-muted"> ({summary.data?.entry_count ?? 0} entries)</span>
            )}
            {estimateSeconds !== null && totalSeconds > estimateSeconds ? (
              <span className="ms-2 text-danger-700">Over estimate</span>
            ) : null}
          </p>
          {percent !== null ? (
            <div
              role="progressbar"
              aria-label="Tracked time vs estimate"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={percent}
              className="h-2 w-full overflow-hidden rounded-full bg-bg-muted"
            >
              <div
                className={
                  totalSeconds > (estimateSeconds ?? Number.MAX_SAFE_INTEGER)
                    ? 'h-full rounded-full bg-danger-600'
                    : 'h-full rounded-full bg-accent-500'
                }
                style={{ width: percent + '%' }}
              />
            </div>
          ) : null}
        </div>
      )}

      {readOnly ? null : (
        <div className="flex flex-wrap items-center gap-2">
          {runningHere && runningEntry !== null ? (
            <>
              <ElapsedClock startedAt={runningEntry.started_at ?? new Date().toISOString()} />
              <Button
                type="button"
                size="sm"
                variant="secondary"
                className="touch-target"
                loading={stopTimer.isPending}
                onClick={handleStopHere}
              >
                <Square size={14} aria-hidden="true" /> Stop timer
              </Button>
            </>
          ) : (
            <Button
              type="button"
              size="sm"
              className="touch-target"
              loading={startTimer.isPending}
              onClick={handleStart}
            >
              <Play size={14} aria-hidden="true" /> Start timer
            </Button>
          )}
          {runningEntry !== null && !runningHere ? (
            <span className="text-caption text-fg-muted">
              A timer is running on task #{runningEntry.task_id}.
            </span>
          ) : null}
        </div>
      )}

      {readOnly ? null : (
        <form
          onSubmit={handleManualSubmit}
          className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5"
        >
          <Field id="time-work-date" label="Date">
            <Input
              aria-label="Work date"
              type="date"
              value={workDate}
              onChange={(event) => setWorkDate(event.target.value)}
            />
          </Field>
          <FormField
            id="time-minutes"
            label="Minutes"
            type="number"
            min={1}
            value={minutes}
            onChange={setMinutes}
          />
          <FormField
            id="time-description"
            label="Note"
            value={description}
            onChange={setDescription}
            placeholder="What did you work on?"
            autoComplete="off"
          />
          <label htmlFor="time-billable" className="flex items-center gap-2 text-small text-fg">
            <input
              id="time-billable"
              type="checkbox"
              className="size-4 rounded border-border"
              checked={billable}
              onChange={(event) => setBillable(event.target.checked)}
            />
            Billable
          </label>
          <div className="flex items-end">
            <Button
              type="submit"
              size="sm"
              variant="secondary"
              className="touch-target w-full"
              loading={createEntry.isPending}
            >
              Add entry
            </Button>
          </div>
        </form>
      )}

      {entries.isError ? (
        <p className="text-small text-danger-700">Could not load time entries.</p>
      ) : entries.isLoading ? (
        <Skeleton lines={2} />
      ) : visibleEntries.length === 0 ? (
        <p className="text-small text-fg-muted">No time tracked on this task yet.</p>
      ) : (
        <>
          <ul className="space-y-1.5" aria-label="Task time entries">
            {visibleEntries.map((entry) => (
              <li key={entry.id} className="flex flex-wrap items-center gap-2 text-small">
                <span className="tabular-nums text-fg-muted">{entry.work_date}</span>
                <span className="font-medium tabular-nums text-fg">
                  {entry.is_running ? 'Running' : formatDuration(entry.duration_seconds)}
                </span>
                {entry.is_running ? <Badge variant="info">Timer</Badge> : null}
                <Badge variant={entry.billable ? 'success' : 'neutral'}>
                  {entry.billable ? 'Billable' : 'Non-billable'}
                </Badge>
                {entry.user_id !== meId ? (
                  <span className="text-fg-muted">{entry.user_display_name ?? 'User'}</span>
                ) : null}
                {entry.description ? (
                  <span className="min-w-0 flex-1 truncate text-fg-muted">{entry.description}</span>
                ) : (
                  <span className="min-w-0 flex-1" />
                )}
                {!readOnly && entry.is_running && entry.can_edit ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    aria-label={`Stop timer entry ${entry.id}`}
                    loading={stopTimeEntry.isPending}
                    onClick={() => handleStopEntry(entry)}
                  >
                    Stop
                  </Button>
                ) : null}
                {!readOnly && !entry.is_running && entry.can_edit ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    aria-label={`Edit time entry ${entry.id}`}
                    onClick={() => setEditTarget(entry)}
                  >
                    <Pencil size={16} aria-hidden="true" />
                  </Button>
                ) : null}
                {!readOnly && entry.can_edit ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    aria-label={`Delete time entry ${entry.id}`}
                    onClick={() => setDeleteTarget(entry)}
                  >
                    <Trash2 size={16} aria-hidden="true" />
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
          {hasMoreEntries ? (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              className="touch-target"
              onClick={() => setEntriesLimit((current) => Math.min(500, current + 100))}
            >
              Show more time entries ({itemRows.length - visibleEntries.length} more)
            </Button>
          ) : entriesLimit >= 500 && itemRows.length >= 500 ? (
            <p className="text-caption text-fg-muted">Showing the first 500 entries.</p>
          ) : null}
        </>
      )}

      {editTarget !== null ? (
        <TimeEntryEditDialog
          entry={editTarget}
          pending={updateEntry.isPending}
          onClose={() => setEditTarget(null)}
          onSave={handleEditSave}
        />
      ) : null}

      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete this time entry?"
        description={
          deleteTarget === null
            ? undefined
            : `The ${formatDuration(deleteTarget.duration_seconds)} entry on ${deleteTarget.work_date} will be removed.`
        }
        confirmLabel="Delete entry"
        onConfirm={() => {
          if (deleteTarget === null) return;
          const target = deleteTarget;
          setDeleteTarget(null);
          deleteEntry.mutate(
            { entryId: target.id, version: target.version },
            {
              onSuccess: () => toast.success('Time entry deleted'),
              onError: (error) =>
                toast.error(errorMessage(error, 'Could not delete the time entry.')),
            },
          );
        }}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        loading={deleteEntry.isPending}
      />
    </Section>
  );
}

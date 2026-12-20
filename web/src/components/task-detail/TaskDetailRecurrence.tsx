/**
 * Recurrence and reminder controls for the task slideover.
 *
 * Recurrence is a task sub-resource (`GET/PUT/DELETE
 * /tasks/{id}/recurrence`) carrying the task's optimistic version, so a
 * stale save surfaces the same 409 conflict as any other task write. The
 * editor offers the structured parts plus an advanced RRULE field (the
 * server subset); the reminder lead is a plain task patch where empty
 * means "instance default" and 0 disables due-soon reminders.
 */
import { Button, ConfirmDialog, Field, FormField, Input, SelectField } from '@ui';
import { useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import { ApiError } from '../../api/client';
import type { TaskDetailRead, TaskPatchPayload } from '../../api/hooks';
import { useDeleteTaskRecurrence, useSetTaskRecurrence, useTaskRecurrence } from '../../api/hooks';
import { Section } from './Section';

export interface TaskDetailRecurrenceProps {
  task: TaskDetailRead;
  readOnly: boolean;
  onPatch: (partial: TaskPatchPayload, callbacks?: { onSuccess?: () => void }) => void;
}

const FREQUENCIES = ['daily', 'weekly', 'monthly', 'yearly'] as const;
const WEEKDAY_LABELS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] as const;

export function TaskDetailRecurrence({ task, readOnly, onPatch }: TaskDetailRecurrenceProps) {
  const ruleQuery = useTaskRecurrence(task.id);
  const setRule = useSetTaskRecurrence(task.project_id);
  const deleteRule = useDeleteTaskRecurrence(task.project_id);
  const rule = ruleQuery.data ?? null;
  const missing = ruleQuery.error instanceof ApiError && ruleQuery.error.status === 404;

  const [freq, setFreq] = useState<(typeof FREQUENCIES)[number]>('weekly');
  const [interval, setIntervalValue] = useState('1');
  const [weekdays, setWeekdays] = useState<number[]>([]);
  const [monthDays, setMonthDays] = useState('');
  const [untilDate, setUntilDate] = useState('');
  const [timezone, setTimezone] = useState(
    () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
  );
  const [rrule, setRrule] = useState('');
  const [reminderDraft, setReminderDraft] = useState('');
  const [confirmRemove, setConfirmRemove] = useState(false);

  const hydratedRule = useRef<{ id: number; version: number } | null>(null);
  useEffect(() => {
    // The detail fetch stub used by the section tests answers any /tasks/{id}
    // sub-path; only hydrate from a payload that actually looks like a rule.
    // Skip refetches of the same rule version so unsaved edits survive a
    // window-focus refetch.
    if (rule === null || typeof rule.freq !== 'string') return;
    if (hydratedRule.current?.id === rule.id && hydratedRule.current?.version === rule.version) {
      return;
    }
    hydratedRule.current = { id: rule.id, version: rule.version };
    setFreq(rule.freq);
    setIntervalValue(String(rule.interval));
    setWeekdays(rule.weekdays ?? []);
    setMonthDays((rule.month_days ?? []).join(', '));
    setUntilDate(rule.until_date ?? '');
    setTimezone(rule.timezone);
    setRrule('');
  }, [rule]);

  useEffect(() => {
    setReminderDraft(task.reminder_lead_minutes === null ? '' : String(task.reminder_lead_minutes));
  }, [task.reminder_lead_minutes]);

  const toggleWeekday = (isoDay: number) => {
    setWeekdays((current) =>
      current.includes(isoDay)
        ? current.filter((day) => day !== isoDay)
        : [...current, isoDay].sort((a, b) => a - b),
    );
  };

  const saveReminder = () => {
    const trimmed = reminderDraft.trim();
    if (trimmed === '') {
      if (task.reminder_lead_minutes !== null) onPatch({ reminder_lead_minutes: null });
      return;
    }
    const parsed = Number.parseInt(trimmed, 10);
    if (!Number.isFinite(parsed) || parsed < 0 || parsed > 10080) {
      toast.error('Reminder lead must be 0-10080 minutes (0 disables, empty uses default).');
      return;
    }
    onPatch({ reminder_lead_minutes: parsed });
  };

  const saveRule = () => {
    const days = monthDays
      .split(',')
      .map((part) => Number.parseInt(part.trim(), 10))
      .filter((day) => Number.isFinite(day));
    setRule.mutate(
      {
        taskId: task.id,
        payload: {
          version: task.version,
          interval: Number.parseInt(interval, 10) || 1,
          timezone,
          ...(rrule.trim() !== ''
            ? { rrule: rrule.trim() }
            : {
                freq,
                weekdays: freq === 'weekly' ? weekdays : null,
                month_days: freq === 'monthly' ? days : null,
                until_date: untilDate === '' ? null : untilDate,
              }),
        },
      },
      {
        onSuccess: () => toast.success('Recurrence saved'),
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not save recurrence.'),
      },
    );
  };

  const removeRule = () => {
    deleteRule.mutate(
      { taskId: task.id, version: task.version },
      {
        onSuccess: () => toast.success('Recurrence removed'),
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not remove recurrence.'),
      },
    );
  };

  return (
    <Section title="Repeat &amp; reminders">
      <div className="space-y-4">
        <p className="text-sm text-fg-muted">
          {rule === null
            ? 'This task does not repeat.'
            : `Repeats ${rule.rrule} (${rule.timezone})`}
        </p>
        {ruleQuery.isError && !missing ? (
          <p className="text-small text-danger-700">
            Could not load the recurrence rule
            {ruleQuery.error instanceof Error ? `: ${ruleQuery.error.message}` : '.'}
          </p>
        ) : null}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <SelectField
            id="task-recurrence-freq"
            label="Frequency"
            value={freq}
            disabled={readOnly}
            options={FREQUENCIES.map((value) => ({ value, label: value }))}
            onChange={(value) => setFreq(value as (typeof FREQUENCIES)[number])}
          />
          <Field id="task-recurrence-interval" label="Every N periods">
            <Input
              aria-label="Every N periods"
              type="number"
              min={1}
              max={365}
              step={1}
              value={interval}
              disabled={readOnly}
              onChange={(event) => setIntervalValue(event.target.value)}
            />
          </Field>
        </div>

        {freq === 'weekly' ? (
          <Field id="task-recurrence-weekdays" label="Weekdays">
            <div className="flex flex-wrap gap-1">
              {WEEKDAY_LABELS.map((label, index) => {
                const isoDay = index + 1;
                const active = weekdays.includes(isoDay);
                return (
                  <Button
                    key={label}
                    type="button"
                    size="sm"
                    variant={active ? 'primary' : 'secondary'}
                    aria-pressed={active}
                    disabled={readOnly}
                    onClick={() => toggleWeekday(isoDay)}
                  >
                    {label}
                  </Button>
                );
              })}
            </div>
          </Field>
        ) : null}

        {freq === 'monthly' ? (
          <FormField
            id="task-recurrence-month-days"
            label="Days of month"
            placeholder="1, 15, 31"
            value={monthDays}
            disabled={readOnly}
            onChange={setMonthDays}
          />
        ) : null}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <FormField
            id="task-recurrence-timezone"
            label="Timezone"
            placeholder="Europe/Berlin"
            value={timezone}
            disabled={readOnly}
            onChange={setTimezone}
          />
          <Field id="task-recurrence-until" label="Until (optional)">
            <Input
              aria-label="Until"
              type="date"
              value={untilDate}
              disabled={readOnly}
              onChange={(event) => setUntilDate(event.target.value)}
            />
          </Field>
        </div>

        <FormField
          id="task-recurrence-rrule"
          label="Advanced RRULE (optional, overrides the parts above)"
          placeholder="FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE"
          value={rrule}
          disabled={readOnly}
          onChange={setRrule}
        />

        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            disabled={readOnly || setRule.isPending}
            onClick={saveRule}
          >
            {rule === null ? 'Set recurrence' : 'Save recurrence'}
          </Button>
          {rule !== null ? (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={readOnly || deleteRule.isPending}
              onClick={() => setConfirmRemove(true)}
            >
              Remove
            </Button>
          ) : null}
        </div>

        <hr className="border-border" />

        <div className="flex flex-wrap items-end gap-2">
          <Field id="task-reminder-lead" label="Due-soon reminder lead (minutes)">
            <Input
              aria-label="Due-soon reminder lead (minutes)"
              type="number"
              min={0}
              max={10080}
              step={1}
              placeholder="Instance default"
              value={reminderDraft}
              disabled={readOnly}
              onChange={(event) => setReminderDraft(event.target.value)}
            />
          </Field>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={readOnly}
            onClick={saveReminder}
          >
            Save reminder
          </Button>
        </div>
        <p className="text-xs text-fg-muted">
          Empty uses the instance default; 0 disables the due-soon reminder for this task. Overdue
          reminders follow the instance setting.
        </p>
      </div>
      <ConfirmDialog
        open={confirmRemove}
        title="Remove this recurrence?"
        description="The series stops after the current task; already generated occurrences are kept."
        confirmLabel="Remove recurrence"
        onConfirm={() => {
          setConfirmRemove(false);
          removeRule();
        }}
        onOpenChange={(open) => {
          if (!open) setConfirmRemove(false);
        }}
      />
    </Section>
  );
}

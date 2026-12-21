/** Shared edit dialog for one time entry (date, minutes, note, billable). */
import { Button, Dialog, Field, FormField, Input, Switch } from '@ui';
import { type FormEvent, useState } from 'react';
import type { TimeEntryPatchPayload, TimeEntryRead } from '../api/types';

interface TimeEntryEditDialogProps {
  entry: TimeEntryRead;
  pending: boolean;
  onClose: () => void;
  onSave: (payload: TimeEntryPatchPayload) => void;
}

export function TimeEntryEditDialog({ entry, pending, onClose, onSave }: TimeEntryEditDialogProps) {
  const [workDate, setWorkDate] = useState(entry.work_date);
  const [minutes, setMinutes] = useState(
    String(Math.max(1, Math.round((entry.duration_seconds ?? 60) / 60))),
  );
  const [note, setNote] = useState(entry.description ?? '');
  const [billable, setBillable] = useState(entry.billable);

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const parsed = Number.parseInt(minutes, 10);
    if (!Number.isFinite(parsed) || parsed < 1 || parsed > 1440 || workDate === '') return;
    const trimmed = note.trim();
    onSave({
      work_date: workDate,
      duration_seconds: parsed * 60,
      description: trimmed === '' ? null : trimmed,
      billable,
      version: entry.version,
    });
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title="Edit time entry"
      description="Update the date, duration, note or billable flag."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <Field id="edit-time-date" label="Date">
          <Input
            aria-label="Work date"
            type="date"
            value={workDate}
            onChange={(event) => setWorkDate(event.target.value)}
          />
        </Field>
        <FormField
          id="edit-time-minutes"
          label="Minutes"
          type="number"
          min={1}
          value={minutes}
          onChange={setMinutes}
        />
        <FormField
          id="edit-time-note"
          label="Note"
          value={note}
          onChange={setNote}
          autoComplete="off"
        />
        <div className="flex items-center gap-3">
          <Switch
            id="edit-time-billable"
            aria-label="Billable"
            checked={billable}
            onCheckedChange={setBillable}
          />
          <label htmlFor="edit-time-billable" className="text-sm text-fg">
            Billable
          </label>
        </div>
        <div className="flex justify-end gap-2">
          <Button
            type="button"
            variant="ghost"
            className="touch-target"
            onClick={onClose}
            disabled={pending}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            className="touch-target"
            loading={pending}
            disabled={workDate === ''}
          >
            Save entry
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

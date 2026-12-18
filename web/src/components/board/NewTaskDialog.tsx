import { Button, Dialog, Field, FormField, Select } from '@ui';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import { type ProjectMemberRead, type StatusSummary, useCreateTask } from '../../api/hooks';

/**
 * Project header "New task" dialog: title plus optional status/assignee
 * selects. Mounted only while open (parent conditionally renders), so
 * every open starts from clean field state.
 */
export interface NewTaskDialogProps {
  projectId: number;
  boardId: number | null;
  statuses: readonly StatusSummary[];
  members: readonly ProjectMemberRead[];
  defaultStatusId: number | null;
  onClose: () => void;
}

export function NewTaskDialog({
  projectId,
  boardId,
  statuses,
  members,
  defaultStatusId,
  onClose,
}: NewTaskDialogProps) {
  const createTask = useCreateTask(projectId);
  const [title, setTitle] = useState('');
  const [statusId, setStatusId] = useState<string>(
    defaultStatusId !== null ? String(defaultStatusId) : '',
  );
  const [assigneeId, setAssigneeId] = useState('');

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed) return;
    const parsedStatus = Number.parseInt(statusId, 10);
    const parsedAssignee = Number.parseInt(assigneeId, 10);
    createTask.mutate(
      {
        title: trimmed,
        ...(Number.isFinite(parsedStatus) ? { status_id: parsedStatus } : {}),
        ...(boardId !== null ? { board_id: boardId } : {}),
        ...(Number.isFinite(parsedAssignee) && assigneeId !== ''
          ? { assignee_id: parsedAssignee }
          : {}),
      },
      {
        onSuccess: () => {
          toast.success('Task created');
          onClose();
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not create the task.')),
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title="New task"
      description="Add a task to this project."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <FormField
          id="new-task-title"
          label="Title"
          value={title}
          onChange={setTitle}
          required
          placeholder="Task title"
        />
        <Field id="new-task-status" label="Status">
          <Select
            value={statusId}
            onChange={(event) => setStatusId(event.target.value)}
            aria-label="Status"
          >
            {statuses.map((status) => (
              <option key={status.id} value={status.id}>
                {status.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field id="new-task-assignee" label="Assignee (optional)">
          <Select
            value={assigneeId}
            onChange={(event) => setAssigneeId(event.target.value)}
            aria-label="Assignee"
          >
            <option value="">Unassigned</option>
            {members.map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {member.display_name}
              </option>
            ))}
          </Select>
        </Field>
        <div className="flex justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="secondary"
            onClick={onClose}
            disabled={createTask.isPending}
          >
            Cancel
          </Button>
          <Button type="submit" disabled={!title.trim()} loading={createTask.isPending}>
            Create task
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

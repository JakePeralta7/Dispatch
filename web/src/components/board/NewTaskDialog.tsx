import { Button, CheckboxField, Dialog, Field, FormField, Input, Select } from '@ui';
import { type FormEvent, useRef, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type ProjectMemberRead,
  type StatusSummary,
  useCreateTask,
  useInstantiateTaskTemplate,
  useTaskTemplates,
} from '../../api/hooks';
import { newIdempotencyKey } from '../../features/templates';
import { isQueuedWrite } from '../../lib/offline/writes';

/**
 * Project header "New task" dialog: title plus optional status/assignee
 * selects. Mounted only while open (parent conditionally renders), so
 * every open starts from clean field state.
 */
export interface NewTaskDialogProps {
  projectId: number;
  workspaceId: number;
  boardId: number | null;
  statuses: readonly StatusSummary[];
  members: readonly ProjectMemberRead[];
  defaultStatusId: number | null;
  onClose: () => void;
}

export function NewTaskDialog({
  projectId,
  workspaceId,
  boardId,
  statuses,
  members,
  defaultStatusId,
  onClose,
}: NewTaskDialogProps) {
  const createTask = useCreateTask(projectId);
  const instantiateTemplate = useInstantiateTaskTemplate(projectId);
  const taskTemplates = useTaskTemplates(workspaceId);
  const templateIdempotencyKey = useRef(newIdempotencyKey());
  const [templateId, setTemplateId] = useState('');
  const [title, setTitle] = useState('');
  const [statusId, setStatusId] = useState<string>(
    defaultStatusId !== null ? String(defaultStatusId) : '',
  );
  const [assigneeId, setAssigneeId] = useState('');
  const [dueDate, setDueDate] = useState('');
  const [milestone, setMilestone] = useState(false);
  const templates = taskTemplates.data?.items ?? [];
  const selectedTemplate = templates.find((template) => String(template.id) === templateId);
  const pending = createTask.isPending || instantiateTemplate.isPending;

  const handleTemplateChange = (value: string) => {
    setTemplateId(value);
    const template = templates.find((candidate) => String(candidate.id) === value);
    if (template !== undefined) {
      setTitle(template.title);
    }
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed) return;
    if (milestone && dueDate === '') {
      toast.error('A milestone needs a due date.');
      return;
    }
    const parsedStatus = Number.parseInt(statusId, 10);
    const parsedAssignee = Number.parseInt(assigneeId, 10);
    if (selectedTemplate !== undefined) {
      instantiateTemplate.mutate(
        {
          templateId: selectedTemplate.id,
          idempotencyKey: templateIdempotencyKey.current,
          payload: {
            title: trimmed,
            ...(Number.isFinite(parsedStatus) ? { status_id: parsedStatus } : {}),
            ...(boardId !== null ? { board_id: boardId } : {}),
            ...(Number.isFinite(parsedAssignee) && assigneeId !== ''
              ? { assignee_id: parsedAssignee }
              : {}),
            ...(dueDate !== '' ? { due_date: dueDate } : {}),
            ...(milestone ? { is_milestone: true } : {}),
          },
        },
        {
          onSuccess: () => {
            toast.success('Task created from template');
            onClose();
          },
          onError: (error) =>
            toast.error(errorMessage(error, 'Could not create the task from the template.')),
        },
      );
      return;
    }
    createTask.mutate(
      {
        title: trimmed,
        ...(Number.isFinite(parsedStatus) ? { status_id: parsedStatus } : {}),
        ...(boardId !== null ? { board_id: boardId } : {}),
        ...(Number.isFinite(parsedAssignee) && assigneeId !== ''
          ? { assignee_id: parsedAssignee }
          : {}),
        ...(dueDate !== '' ? { due_date: dueDate } : {}),
        ...(milestone ? { is_milestone: true } : {}),
      },
      {
        onSuccess: (result) => {
          toast.success(
            isQueuedWrite(result)
              ? 'Task saved offline - it will be created when you reconnect.'
              : 'Task created',
          );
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
        {templates.length > 0 ? (
          <Field
            id="new-task-template"
            label="Start from template (optional)"
            hint="The template supplies defaults; the status picked below wins."
          >
            <Select
              value={templateId}
              onChange={(event) => handleTemplateChange(event.target.value)}
              aria-label="Task template"
            >
              <option value="">Blank task</option>
              {templates.map((template) => (
                <option key={template.id} value={template.id}>
                  {template.name}
                </option>
              ))}
            </Select>
          </Field>
        ) : null}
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
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field id="new-task-due" label="Due date (optional)">
            <Input
              aria-label="Due date"
              type="date"
              value={dueDate}
              onChange={(event) => setDueDate(event.target.value)}
            />
          </Field>
          <div className="flex items-end pb-2">
            <CheckboxField
              id="new-task-milestone"
              label="Milestone"
              checked={milestone}
              onChange={setMilestone}
            />
          </div>
        </div>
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
          <Button type="button" variant="secondary" onClick={onClose} disabled={pending}>
            Cancel
          </Button>
          <Button type="submit" disabled={!title.trim()} loading={pending}>
            Create task
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

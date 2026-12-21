import { Alert, Button, Dialog, FormField, SelectField } from '@ui';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import { type TaskPriority, useCreateTaskTemplate } from '../../api/hooks';

const PRIORITY_OPTIONS: { value: TaskPriority; label: string }[] = [
  { value: 'none', label: 'None' },
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
  { value: 'urgent', label: 'Urgent' },
];

export interface CreateTaskTemplateDialogProps {
  workspaceId: number;
  onClose: () => void;
}

/**
 * Task-template editor (create only): the reusable definition carries a
 * default title, priority, tag names and subtask titles. Custom-field values
 * and status defaults are supported by the API and shown in the library row.
 */
export function CreateTaskTemplateDialog({ workspaceId, onClose }: CreateTaskTemplateDialogProps) {
  const createTemplate = useCreateTaskTemplate(workspaceId);
  const [name, setName] = useState('');
  const [title, setTitle] = useState('');
  const [priority, setPriority] = useState<TaskPriority>('none');
  const [tags, setTags] = useState('');
  const [subtasks, setSubtasks] = useState('');
  const [serverError, setServerError] = useState<string | null>(null);

  const tagNames = tags
    .split(',')
    .map((tag) => tag.trim())
    .filter(Boolean);
  const subtaskTitles = subtasks
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim() || !title.trim()) return;
    setServerError(null);
    createTemplate.mutate(
      {
        name: name.trim(),
        title: title.trim(),
        priority,
        ...(tagNames.length ? { tag_names: tagNames } : {}),
        ...(subtaskTitles.length
          ? {
              subtasks: subtaskTitles.map((subtask) => ({
                title: subtask,
                priority: 'none' as const,
              })),
            }
          : {}),
      },
      {
        onSuccess: () => {
          toast.success('Task template created');
          onClose();
        },
        onError: (error) =>
          setServerError(errorMessage(error, 'Could not create the task template.')),
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !createTemplate.isPending) onClose();
      }}
      title="New task template"
      description="Reusable defaults for tasks you create often."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {serverError !== null ? (
          <Alert variant="error" role="alert">
            {serverError}
          </Alert>
        ) : null}
        <FormField
          id="task-template-name"
          label="Template name"
          value={name}
          onChange={setName}
          required
        />
        <FormField
          id="task-template-title"
          label="Default task title"
          value={title}
          onChange={setTitle}
          required
        />
        <SelectField
          id="task-template-priority"
          label="Priority"
          value={priority}
          onChange={(value) => setPriority(value as TaskPriority)}
          options={PRIORITY_OPTIONS}
        />
        <FormField
          id="task-template-tags"
          label="Tags (comma separated, optional)"
          value={tags}
          onChange={setTags}
        />
        <FormField
          id="task-template-subtasks"
          label="Subtasks (one title per line, optional)"
          type="textarea"
          value={subtasks}
          onChange={setSubtasks}
        />
        <div className="flex justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="secondary"
            onClick={onClose}
            disabled={createTemplate.isPending}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            disabled={!name.trim() || !title.trim()}
            loading={createTemplate.isPending}
          >
            Create template
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

import { Alert, Button, Dialog, FormField } from '@ui';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import { useCreateProjectTemplate } from '../../api/hooks';

export interface SaveProjectTemplateDialogProps {
  workspaceId: number;
  projectId: number;
  projectName: string;
  onClose: () => void;
}

/**
 * Save-as-template dialog: snapshots the whole project (statuses, boards,
 * fields, tasks, subtasks, tags, relations and relative dates) into the
 * workspace library. Server 409/422 errors stay inline and keep the dialog
 * open so the name can be corrected.
 */
export function SaveProjectTemplateDialog({
  workspaceId,
  projectId,
  projectName,
  onClose,
}: SaveProjectTemplateDialogProps) {
  const createTemplate = useCreateProjectTemplate(workspaceId);
  const [name, setName] = useState(`${projectName} template`);
  const [description, setDescription] = useState('');
  const [serverError, setServerError] = useState<string | null>(null);

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim()) return;
    setServerError(null);
    createTemplate.mutate(
      {
        project_id: projectId,
        name: name.trim(),
        ...(description.trim() ? { description: description.trim() } : {}),
      },
      {
        onSuccess: () => {
          toast.success('Project saved as template');
          onClose();
        },
        onError: (error) =>
          setServerError(errorMessage(error, 'Could not save the project as a template.')),
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !createTemplate.isPending) onClose();
      }}
      title="Save project as template"
      description="Reuse this project's structure, tasks and fields for future work."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {serverError !== null ? (
          <Alert variant="error" role="alert">
            {serverError}
          </Alert>
        ) : null}
        <FormField
          id="project-template-name"
          label="Template name"
          value={name}
          onChange={(value) => {
            setName(value);
            setServerError(null);
          }}
          required
        />
        <FormField
          id="project-template-description"
          label="Description (optional)"
          value={description}
          onChange={setDescription}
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
          <Button type="submit" disabled={!name.trim()} loading={createTemplate.isPending}>
            Save template
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

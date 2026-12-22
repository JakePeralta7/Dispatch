import { Alert, Button, Card, Dialog, FormField, SelectField, SettingsSaveBar } from '@ui';
import { type FormEvent, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type ProjectRead,
  useArchiveProject,
  useDeleteProject,
  useUpdateProject,
} from '../../api/hooks';
import { useLeaveGuard } from '../../features/settings/useLeaveGuard';

interface ProjectDetailsSectionProps {
  project: ProjectRead;
  /** Effective project admin+ (rename, archive). */
  canManage: boolean;
  /** Project owner or workspace admin+ (delete). */
  canDelete: boolean;
}

function DeleteProjectDialog({ project, onClose }: { project: ProjectRead; onClose: () => void }) {
  const navigate = useNavigate();
  const deleteProject = useDeleteProject();
  const [confirmation, setConfirmation] = useState('');
  const [error, setError] = useState<string | null>(null);
  const matches = confirmation === project.name;

  const handleDelete = () => {
    if (!matches) return;
    setError(null);
    deleteProject.mutate(
      { projectId: project.id },
      {
        onSuccess: () => {
          toast.success(`${project.name} deleted`);
          onClose();
          navigate('/');
        },
        onError: (cause) => setError(errorMessage(cause, 'Could not delete the project.')),
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !deleteProject.isPending) onClose();
      }}
      title={`Delete ${project.name}?`}
      description="The project is soft-deleted: it disappears from every list and cannot be opened. This cannot be undone from the app."
    >
      <div className="space-y-4">
        {error !== null ? (
          <Alert variant="error" role="alert">
            {error}
          </Alert>
        ) : null}
        <FormField
          id="delete-project-confirmation"
          label={`Type "${project.name}" to confirm`}
          value={confirmation}
          onChange={setConfirmation}
          autoComplete="off"
          required
        />
        <div className="flex justify-end gap-2">
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            onClick={onClose}
            disabled={deleteProject.isPending}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="danger"
            className="touch-target"
            disabled={!matches}
            loading={deleteProject.isPending}
            onClick={handleDelete}
          >
            Delete project
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

/**
 * Project details: rename/describe, archive or unarchive, and the typed
 * delete confirmation. Every control obeys the effective role; server-side
 * 403/409 responses surface inline.
 */
export function ProjectDetailsSection({
  project,
  canManage,
  canDelete,
}: ProjectDetailsSectionProps) {
  const updateProject = useUpdateProject();
  const archiveProject = useArchiveProject();
  const [name, setName] = useState(project.name);
  const [description, setDescription] = useState(project.description ?? '');
  const [dependencyPolicy, setDependencyPolicy] = useState(project.dependency_enforcement);
  const [error, setError] = useState<string | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);

  const dirty =
    name.trim() !== project.name ||
    description !== (project.description ?? '') ||
    dependencyPolicy !== project.dependency_enforcement;
  const canSubmit = canManage && name.trim() !== '' && dirty && !updateProject.isPending;
  const leaveGuard = useLeaveGuard({ dirty });

  const handleDiscard = () => {
    setName(project.name);
    setDescription(project.description ?? '');
    setDependencyPolicy(project.dependency_enforcement);
    setError(null);
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!canSubmit) {
      // The save bar stays enabled while dirty so Discard can always reset,
      // including the invalid empty-name state: explain why Save did nothing.
      if (dirty && name.trim() === '') setError('Name is required.');
      return;
    }
    setError(null);
    try {
      await updateProject.mutateAsync({
        projectId: project.id,
        payload: {
          name: name.trim(),
          description: description.trim() === '' ? null : description.trim(),
          // Only send the policy when it changed: untouched saves keep the
          // historical payload shape.
          ...(dependencyPolicy === project.dependency_enforcement
            ? {}
            : { dependency_enforcement: dependencyPolicy }),
        },
      });
      // The payload is trimmed server-side; mirror it so the form is not
      // left dirty by whitespace only.
      setName(name.trim());
      setDescription(description.trim());
      toast.success('Project updated');
    } catch (cause) {
      setError(errorMessage(cause, 'Could not update the project.'));
    }
  };

  const handleArchiveToggle = () => {
    setError(null);
    const onError = (cause: unknown) =>
      setError(errorMessage(cause, 'Could not change the archive state.'));
    if (project.is_archived) {
      updateProject.mutate({ projectId: project.id, payload: { is_archived: false } }, { onError });
    } else {
      archiveProject.mutate({ projectId: project.id }, { onError });
    }
  };

  return (
    <Card className="space-y-5 p-6">
      <div>
        <h2 id="project-details-heading" className="text-lg font-semibold text-fg">
          Project details
        </h2>
        <p className="text-sm text-fg-muted">
          Rename the project, edit its description, or archive it when the work is done.
        </p>
      </div>
      {!canManage ? (
        <Alert variant="info" role="status">
          Only project admins and owners can change these settings.
        </Alert>
      ) : null}
      {project.is_archived ? (
        <Alert variant="warning" role="status">
          This project is archived: it is hidden from active lists and its task board is read-only.
          These settings stay editable until you unarchive it.
        </Alert>
      ) : null}
      {error !== null ? (
        <Alert variant="error" role="alert">
          {error}
        </Alert>
      ) : null}
      <form
        onSubmit={handleSubmit}
        className="space-y-4"
        aria-labelledby="project-details-heading"
        noValidate
      >
        <FormField
          id="project-name"
          label="Name"
          value={name}
          onChange={(value) => {
            setName(value);
            setError(null);
          }}
          disabled={!canManage}
          required
        />
        <FormField
          id="project-description"
          label="Description"
          type="textarea"
          rows={3}
          value={description}
          onChange={(value) => {
            setDescription(value);
            setError(null);
          }}
          disabled={!canManage}
        />
        <div className="space-y-1.5">
          <SelectField
            id="project-dependency-enforcement"
            label="Dependency enforcement"
            value={dependencyPolicy}
            onChange={(next) => {
              if (next === 'off' || next === 'warn' || next === 'block') {
                setDependencyPolicy(next);
                setError(null);
              }
            }}
            disabled={!canManage}
            options={[
              { value: 'off', label: 'Off - ignore blocked dependencies' },
              { value: 'warn', label: 'Warn - confirm before starting a blocked task' },
              { value: 'block', label: 'Block - refuse to start a blocked task' },
            ]}
          />
          <p className="text-caption text-fg-muted">
            Applies when a task with unfinished blocking dependencies moves into an in-progress
            status.
          </p>
        </div>
        {canManage ? (
          <div className="flex flex-wrap justify-end gap-2">
            <Button
              type="button"
              variant="secondary"
              className="touch-target"
              onClick={handleArchiveToggle}
              loading={archiveProject.isPending || updateProject.isPending}
            >
              {project.is_archived ? 'Unarchive project' : 'Archive project'}
            </Button>
          </div>
        ) : null}
        {canManage ? (
          <SettingsSaveBar
            sticky={false}
            dirty={dirty}
            saving={updateProject.isPending}
            saveLabel="Save project"
            discardLabel="Discard changes"
            className="[&_button]:touch-target"
            onDiscard={handleDiscard}
            summary={<span>Project details</span>}
          />
        ) : null}
      </form>
      {leaveGuard.dialog}
      {canDelete ? (
        <div className="space-y-2 rounded-lg border border-danger-500/40 p-4">
          <h3 className="font-medium text-fg">Danger zone</h3>
          <p className="text-sm text-fg-muted">
            Deleting removes the project from every list. Tasks and history stay in the database but
            are no longer reachable through the app.
          </p>
          <Button
            type="button"
            variant="danger-outline"
            className="touch-target"
            onClick={() => setDeleteOpen(true)}
          >
            Delete project
          </Button>
        </div>
      ) : null}
      {deleteOpen ? (
        <DeleteProjectDialog project={project} onClose={() => setDeleteOpen(false)} />
      ) : null}
    </Card>
  );
}

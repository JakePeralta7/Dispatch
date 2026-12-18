import { Alert, Button, Dialog, FormField, SelectField } from '@ui';
import { type FormEvent, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { errorMessage } from '../api/errors';
import { useCreateProject, useCreateWorkspace, type WorkspaceRead } from '../api/hooks';

/**
 * Home 'New project' dialog: pick an existing workspace or create one
 * inline (name only -- the server derives its slug), then name the project.
 * The project slug auto-derives from the project name (editable) and the
 * key prefix auto-derives as 2-5 uppercase alphanumerics (editable).
 * Server 409/422 errors surface inline and keep the dialog open.
 */

const NEW_WORKSPACE = '__new__';
const KEY_PREFIX_PATTERN = /^[A-Z0-9]{2,5}$/;

function slugifyProjectName(value: string): string {
  const slug = value
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+/, '')
    .replace(/-+$/, '')
    .slice(0, 150)
    .replace(/-+$/, '');
  return slug;
}

function deriveKeyPrefix(value: string): string {
  return value
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, '')
    .slice(0, 5);
}

export interface NewProjectDialogProps {
  workspaces: readonly WorkspaceRead[];
  onClose: () => void;
}

export function NewProjectDialog({ workspaces, onClose }: NewProjectDialogProps) {
  const navigate = useNavigate();
  const createWorkspace = useCreateWorkspace();
  const createProject = useCreateProject();
  const [workspaceChoice, setWorkspaceChoice] = useState<string>(() =>
    workspaces.length > 0 ? String(workspaces[0].id) : NEW_WORKSPACE,
  );
  const [createdWorkspaces, setCreatedWorkspaces] = useState<WorkspaceRead[]>([]);
  const [workspaceName, setWorkspaceName] = useState('');
  const [projectName, setProjectName] = useState('');
  const [slug, setSlug] = useState('');
  const [slugTouched, setSlugTouched] = useState(false);
  const [keyPrefix, setKeyPrefix] = useState('');
  const [prefixTouched, setPrefixTouched] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);

  const pending = createWorkspace.isPending || createProject.isPending;
  const knownWorkspaces = [
    ...createdWorkspaces,
    ...workspaces.filter((w) => !createdWorkspaces.some((c) => c.id === w.id)),
  ];
  const workspaceOptions = [
    ...knownWorkspaces.map((w) => ({ value: String(w.id), label: w.name })),
    { value: NEW_WORKSPACE, label: 'New workspace…' },
  ];
  const isNewWorkspace = workspaceChoice === NEW_WORKSPACE;
  const keyPrefixInvalid = keyPrefix !== '' && !KEY_PREFIX_PATTERN.test(keyPrefix);
  const canSubmit =
    projectName.trim() !== '' &&
    KEY_PREFIX_PATTERN.test(keyPrefix) &&
    (!isNewWorkspace || workspaceName.trim() !== '') &&
    !pending;

  const handleProjectNameChange = (value: string) => {
    setProjectName(value);
    setServerError(null);
    if (!slugTouched) setSlug(slugifyProjectName(value));
    if (!prefixTouched) setKeyPrefix(deriveKeyPrefix(value));
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!canSubmit) return;
    setServerError(null);
    try {
      let workspaceId: number;
      if (isNewWorkspace) {
        const created = await createWorkspace.mutateAsync({ name: workspaceName.trim() });
        workspaceId = created.id;
        setCreatedWorkspaces((prev) => [created, ...prev.filter((w) => w.id !== created.id)]);
        setWorkspaceChoice(String(created.id));
      } else {
        workspaceId = Number.parseInt(workspaceChoice, 10);
      }
      const trimmedSlug = slug.trim();
      const project = await createProject.mutateAsync({
        workspaceId,
        payload: {
          name: projectName.trim(),
          key_prefix: keyPrefix,
          ...(trimmedSlug !== '' ? { slug: trimmedSlug } : {}),
        },
      });
      onClose();
      navigate('/projects/' + project.id);
    } catch (error) {
      setServerError(errorMessage(error, 'Could not create the project.'));
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title="New project"
      description="Create a project in one of your workspaces, or start a new workspace."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {serverError !== null ? (
          <Alert variant="error" role="alert">
            {serverError}
          </Alert>
        ) : null}
        <SelectField
          id="new-project-workspace"
          label="Workspace"
          value={workspaceChoice}
          onChange={(value) => {
            setWorkspaceChoice(value);
            setServerError(null);
          }}
          options={workspaceOptions}
          disabled={pending}
        />
        {isNewWorkspace ? (
          <FormField
            id="new-project-workspace-name"
            label="Workspace name"
            value={workspaceName}
            onChange={(value) => {
              setWorkspaceName(value);
              setServerError(null);
            }}
            placeholder="Workspace name"
            required
          />
        ) : null}
        <FormField
          id="new-project-name"
          label="Project name"
          value={projectName}
          onChange={handleProjectNameChange}
          placeholder="Project name"
          required
        />
        <FormField
          id="new-project-slug"
          label="Project slug"
          value={slug}
          onChange={(value) => {
            setSlugTouched(true);
            setSlug(value.toLowerCase());
            setServerError(null);
          }}
          hint="Auto-derived from the project name; edit to customise."
          placeholder="project-slug"
        />
        <FormField
          id="new-project-key-prefix"
          label="Key prefix"
          value={keyPrefix}
          onChange={(value) => {
            setPrefixTouched(true);
            setKeyPrefix(
              value
                .toUpperCase()
                .replace(/[^A-Z0-9]/g, '')
                .slice(0, 5),
            );
            setServerError(null);
          }}
          hint="2-5 uppercase letters or digits (e.g. DSP)."
          error={keyPrefixInvalid ? 'Use 2-5 uppercase letters or digits.' : undefined}
          placeholder="DSP"
          required
        />
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="secondary" onClick={onClose} disabled={pending}>
            Cancel
          </Button>
          <Button type="submit" disabled={!canSubmit} loading={pending}>
            Create project
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

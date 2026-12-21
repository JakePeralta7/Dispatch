import { Alert, Badge, Button, Card, ConfirmDialog, Dialog, FormField, SelectField } from '@ui';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type GuestAccess,
  type GuestProjectGrant,
  type GuestRead,
  type ProjectRead,
  useGuests,
  useInviteGuest,
  useMyProjects,
  useRevokeGuest,
  useUpdateGuest,
  type WorkspaceRead,
} from '../../api/hooks';

interface GrantEditorProps {
  projects: readonly ProjectRead[];
  grants: Record<number, GuestAccess>;
  onChange: (grants: Record<number, GuestAccess>) => void;
  disabled?: boolean;
}

/** Checkbox + access select per workspace project. */
function GrantEditor({ projects, grants, onChange, disabled = false }: GrantEditorProps) {
  if (projects.length === 0) {
    return <p className="text-sm text-fg-muted">This workspace has no projects yet.</p>;
  }
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium text-fg">Project access</legend>
      <p className="text-xs text-fg-muted">
        A guest sees only the projects checked here. Read-only can view; comment can also post
        comments.
      </p>
      <ul className="space-y-2">
        {projects.map((project) => {
          const access = grants[project.id];
          const checked = access !== undefined;
          return (
            <li key={project.id} className="flex flex-wrap items-center gap-3">
              <label className="flex min-w-0 flex-1 items-center gap-2 text-sm text-fg">
                <input
                  type="checkbox"
                  className="size-4 rounded border-border"
                  checked={checked}
                  disabled={disabled}
                  onChange={(event) => {
                    const next = { ...grants };
                    if (event.target.checked) next[project.id] = 'read';
                    else delete next[project.id];
                    onChange(next);
                  }}
                />
                <span className="truncate">
                  {project.name}{' '}
                  <span className="font-mono text-xs text-fg-muted">{project.key_prefix}</span>
                </span>
              </label>
              <SelectField
                id={`grant-access-${project.id}`}
                label={`Access for ${project.name}`}
                value={access ?? 'read'}
                onChange={(value) => onChange({ ...grants, [project.id]: value as GuestAccess })}
                options={[
                  { value: 'read', label: 'Read-only' },
                  { value: 'comment', label: 'Can comment' },
                ]}
                disabled={disabled || !checked}
              />
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}

function grantsToPayload(grants: Record<number, GuestAccess>): GuestProjectGrant[] {
  return Object.entries(grants).map(([projectId, access]) => ({
    project_id: Number(projectId),
    access,
  }));
}

function grantsFromGuest(guest: GuestRead): Record<number, GuestAccess> {
  const grants: Record<number, GuestAccess> = {};
  for (const grant of guest.project_grants) {
    grants[grant.project_id] = grant.access;
  }
  return grants;
}

interface InviteGuestDialogProps {
  workspaceId: number;
  projects: readonly ProjectRead[];
  onClose: () => void;
}

function InviteGuestDialog({ workspaceId, projects, onClose }: InviteGuestDialogProps) {
  const invite = useInviteGuest(workspaceId);
  const [userId, setUserId] = useState('');
  const [grants, setGrants] = useState<Record<number, GuestAccess>>({});
  const [error, setError] = useState<string | null>(null);
  const parsedUserId = Number.parseInt(userId, 10);
  const validUserId = Number.isInteger(parsedUserId) && parsedUserId > 0;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!validUserId || invite.isPending) return;
    setError(null);
    try {
      await invite.mutateAsync({
        user_id: parsedUserId,
        project_grants: grantsToPayload(grants),
      });
      toast.success('Guest invited');
      onClose();
    } catch (cause) {
      setError(errorMessage(cause, 'Could not invite the guest.'));
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !invite.isPending) onClose();
      }}
      title="Invite a guest"
      description="Guests are external collaborators: they see only the projects you grant, and never workspace settings, members or admin surfaces."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error !== null ? (
          <Alert variant="error" role="alert">
            {error}
          </Alert>
        ) : null}
        <FormField
          id="guest-user-id"
          label="User ID"
          type="number"
          min={1}
          value={userId}
          onChange={(value) => {
            setUserId(value);
            setError(null);
          }}
          hint="The numeric id of an existing user account."
          required
        />
        <GrantEditor
          projects={projects}
          grants={grants}
          onChange={setGrants}
          disabled={invite.isPending}
        />
        <div className="flex justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            onClick={onClose}
            disabled={invite.isPending}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            className="touch-target"
            loading={invite.isPending}
            disabled={!validUserId}
          >
            Invite guest
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

interface EditGrantsDialogProps {
  workspaceId: number;
  guest: GuestRead;
  projects: readonly ProjectRead[];
  onClose: () => void;
}

function EditGrantsDialog({ workspaceId, guest, projects, onClose }: EditGrantsDialogProps) {
  const update = useUpdateGuest(workspaceId);
  const [grants, setGrants] = useState<Record<number, GuestAccess>>(() => grantsFromGuest(guest));
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (update.isPending) return;
    setError(null);
    try {
      await update.mutateAsync({
        userId: guest.user_id,
        payload: { project_grants: grantsToPayload(grants) },
      });
      toast.success('Guest access updated');
      onClose();
    } catch (cause) {
      setError(errorMessage(cause, 'Could not update the guest.'));
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !update.isPending) onClose();
      }}
      title={`Access for ${guest.display_name}`}
      description="Replace this guest's project grants. Removing every grant leaves no data access."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error !== null ? (
          <Alert variant="error" role="alert">
            {error}
          </Alert>
        ) : null}
        <GrantEditor
          projects={projects}
          grants={grants}
          onChange={setGrants}
          disabled={update.isPending}
        />
        <div className="flex justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            onClick={onClose}
            disabled={update.isPending}
          >
            Cancel
          </Button>
          <Button type="submit" className="touch-target" loading={update.isPending}>
            Save access
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** Guest administration for one workspace (workspace admin+). */
export function GuestsSection({ workspace }: { workspace: WorkspaceRead }) {
  const guests = useGuests(workspace.id);
  const projects = useMyProjects();
  const revoke = useRevokeGuest(workspace.id);
  const [inviting, setInviting] = useState(false);
  const [editing, setEditing] = useState<GuestRead | null>(null);
  const [revoking, setRevoking] = useState<GuestRead | null>(null);
  const [revokeError, setRevokeError] = useState<string | null>(null);
  const canManage = workspace.role === 'admin' || workspace.role === 'owner';
  const workspaceProjects = (projects.data?.items ?? []).filter(
    (project) => project.workspace_id === workspace.id,
  );
  const projectNames = new Map(workspaceProjects.map((project) => [project.id, project.name]));
  const items = guests.data?.items ?? [];

  const handleRevoke = () => {
    if (revoking === null) return;
    setRevokeError(null);
    revoke.mutate(revoking.user_id, {
      onSuccess: () => {
        toast.success('Guest removed');
        setRevoking(null);
      },
      onError: (cause) => setRevokeError(errorMessage(cause, 'Could not remove the guest.')),
    });
  };

  return (
    <Card className="space-y-4 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="guests-heading" className="text-lg font-semibold text-fg">
            Guests
          </h2>
          <p className="text-sm text-fg-muted">
            External collaborators scoped to explicitly granted projects. They cannot see workspace
            settings, members, dashboards or admin surfaces.
          </p>
        </div>
        {canManage ? (
          <Button type="button" className="touch-target" onClick={() => setInviting(true)}>
            Invite guest
          </Button>
        ) : null}
      </div>
      {!canManage ? (
        <Alert variant="info" role="status">
          Only workspace admins and owners can manage guests.
        </Alert>
      ) : null}
      {guests.isLoading ? (
        <p className="text-sm text-fg-muted">Loading guests…</p>
      ) : guests.isError ? (
        <Alert variant="error" role="alert">
          {errorMessage(guests.error, 'Could not load guests.')}
        </Alert>
      ) : items.length === 0 ? (
        <p className="text-sm text-fg-muted">No guests in this workspace.</p>
      ) : (
        <ul aria-label="Guests" className="space-y-2">
          {items.map((guest) => (
            <li key={guest.user_id} className="rounded-lg border border-border p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium text-fg">{guest.display_name}</span>
                <span className="text-sm text-fg-muted">@{guest.username}</span>
                <div className="ml-auto flex flex-wrap gap-2">
                  {canManage ? (
                    <>
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        className="touch-target"
                        onClick={() => setEditing(guest)}
                      >
                        Edit access
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="danger-outline"
                        className="touch-target"
                        onClick={() => {
                          setRevokeError(null);
                          setRevoking(guest);
                        }}
                      >
                        Remove
                      </Button>
                    </>
                  ) : null}
                </div>
              </div>
              <div className="mt-2 flex flex-wrap gap-2">
                {guest.project_grants.length === 0 ? (
                  <span className="text-xs text-fg-muted">No project access</span>
                ) : (
                  guest.project_grants.map((grant) => (
                    <Badge
                      key={grant.project_id}
                      variant={grant.access === 'comment' ? 'info' : 'neutral'}
                    >
                      {projectNames.get(grant.project_id) ?? grant.project_key}:{' '}
                      {grant.access === 'comment' ? 'comment' : 'read'}
                    </Badge>
                  ))
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {inviting ? (
        <InviteGuestDialog
          workspaceId={workspace.id}
          projects={workspaceProjects}
          onClose={() => setInviting(false)}
        />
      ) : null}
      {editing !== null ? (
        <EditGrantsDialog
          workspaceId={workspace.id}
          guest={editing}
          projects={workspaceProjects}
          onClose={() => setEditing(null)}
        />
      ) : null}
      {revoking !== null ? (
        <ConfirmDialog
          open
          title={`Remove ${revoking.display_name}?`}
          description="They lose access to every granted project immediately. Their user account stays."
          confirmLabel="Remove guest"
          variant="danger"
          loading={revoke.isPending}
          error={
            revokeError !== null ? (
              <Alert variant="error" role="alert">
                {revokeError}
              </Alert>
            ) : undefined
          }
          onConfirm={handleRevoke}
          onCancel={() => setRevoking(null)}
        />
      ) : null}
    </Card>
  );
}

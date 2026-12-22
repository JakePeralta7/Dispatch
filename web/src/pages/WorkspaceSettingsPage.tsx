import {
  Alert,
  Badge,
  Breadcrumbs,
  Button,
  Card,
  ConfirmDialog,
  ErrorState,
  FormField,
  PageLayout,
  SettingsSaveBar,
  Skeleton,
} from '@ui';
import { type FormEvent, useId, useState } from 'react';
import { useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  useAddWorkspaceMember,
  useAdminUsers,
  useMe,
  useRemoveWorkspaceMember,
  useUpdateWorkspace,
  useUpdateWorkspaceMember,
  useWorkspace,
  useWorkspaceMembers,
} from '../api/hooks';
import { AddMemberDialog } from '../components/admin/AddMemberDialog';
import { GuestsSection } from '../components/admin/GuestsSection';
import { type MemberRow, MembersSection } from '../components/admin/MembersSection';
import { assignableRoles, roleLabel } from '../features/admin/roles';
import { useLeaveGuard } from '../features/settings/useLeaveGuard';

function parseId(raw: string | undefined): number | null {
  const parsed = raw === undefined ? Number.NaN : Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

interface DetailsFormProps {
  workspaceId: number;
  name: string;
  description: string | null;
  canManage: boolean;
}

function WorkspaceDetailsForm({ workspaceId, name, description, canManage }: DetailsFormProps) {
  const headingId = useId();
  const updateWorkspace = useUpdateWorkspace();
  const [nameValue, setNameValue] = useState(name);
  const [descriptionValue, setDescriptionValue] = useState(description ?? '');
  const [error, setError] = useState<string | null>(null);

  const dirty = nameValue.trim() !== name || descriptionValue !== (description ?? '');
  const canSubmit = canManage && nameValue.trim() !== '' && dirty && !updateWorkspace.isPending;
  const leaveGuard = useLeaveGuard({ dirty });

  const handleDiscard = () => {
    setNameValue(name);
    setDescriptionValue(description ?? '');
    setError(null);
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!canSubmit) {
      // The save bar stays enabled while dirty so Discard can always reset,
      // including the invalid empty-name state: explain why Save did nothing.
      if (dirty && nameValue.trim() === '') setError('Name is required.');
      return;
    }
    setError(null);
    try {
      await updateWorkspace.mutateAsync({
        workspaceId,
        payload: {
          name: nameValue.trim(),
          description: descriptionValue.trim() === '' ? null : descriptionValue.trim(),
        },
      });
      toast.success('Workspace updated');
    } catch (cause) {
      setError(errorMessage(cause, 'Could not update the workspace.'));
    }
  };

  return (
    <Card className="space-y-4 p-6">
      <div>
        <h2 id={headingId} className="text-lg font-semibold text-fg">
          Workspace details
        </h2>
        <p className="text-sm text-fg-muted">
          The name and description shown wherever this workspace appears.
        </p>
      </div>
      {!canManage ? (
        <Alert variant="info" role="status">
          Only workspace admins and owners can change these settings.
        </Alert>
      ) : null}
      {error !== null ? (
        <Alert variant="error" role="alert">
          {error}
        </Alert>
      ) : null}
      <form onSubmit={handleSubmit} className="space-y-4" aria-labelledby={headingId} noValidate>
        <FormField
          id="workspace-name"
          label="Name"
          value={nameValue}
          onChange={(value) => {
            setNameValue(value);
            setError(null);
          }}
          disabled={!canManage}
          required
        />
        <FormField
          id="workspace-description"
          label="Description"
          type="textarea"
          rows={3}
          value={descriptionValue}
          onChange={(value) => {
            setDescriptionValue(value);
            setError(null);
          }}
          disabled={!canManage}
        />
        {canManage ? (
          <SettingsSaveBar
            sticky={false}
            dirty={dirty}
            saving={updateWorkspace.isPending}
            saveLabel="Save workspace"
            discardLabel="Discard changes"
            className="[&_button]:touch-target"
            onDiscard={handleDiscard}
            summary={<span>Workspace details</span>}
          />
        ) : null}
      </form>
      {leaveGuard.dialog}
    </Card>
  );
}

/**
 * Workspace administration: rename/describe the workspace and manage its
 * members and roles. Any member can read it; only admin+ see the controls,
 * and the API returns 403 for anything the role does not allow (404 when the
 * workspace itself is invisible).
 */
export function WorkspaceSettingsPage() {
  const params = useParams();
  const workspaceId = parseId(params.workspaceId);
  const me = useMe();
  const workspace = useWorkspace(workspaceId);
  const members = useWorkspaceMembers(workspaceId);
  // The only user directory is instance-admin-only; other workspace admins
  // fall back to typing a numeric user id in the add dialog.
  const adminUsers = useAdminUsers(me.data?.is_instance_admin === true);
  const addMember = useAddWorkspaceMember();
  const updateMember = useUpdateWorkspaceMember();
  const removeMember = useRemoveWorkspaceMember();
  const [addOpen, setAddOpen] = useState(false);
  const [removing, setRemoving] = useState<MemberRow | null>(null);
  const [removeError, setRemoveError] = useState<string | null>(null);

  if (workspaceId === null) {
    return (
      <PageLayout title="Workspace settings">
        <ErrorState error={new Error('Invalid workspace.')} title="Workspace not found" />
      </PageLayout>
    );
  }

  if (workspace.isLoading) {
    return (
      <PageLayout title="Workspace settings">
        <Skeleton lines={3} />
      </PageLayout>
    );
  }

  if (workspace.isError || workspace.data === undefined) {
    return (
      <PageLayout title="Workspace settings">
        <ErrorState
          error={workspace.error}
          title="Unable to load this workspace"
          onRetry={() => void workspace.refetch()}
        />
      </PageLayout>
    );
  }

  const data = workspace.data;
  const grantable = assignableRoles(data.role);
  const canManage = grantable.length > 0;

  const handleRoleChange = (member: MemberRow, role: (typeof grantable)[number]) => {
    updateMember.mutate(
      { workspaceId, userId: member.user_id, payload: { role } },
      {
        onSuccess: () => toast.success(`${member.display_name} is now ${roleLabel(role)}`),
        onError: (cause) => toast.error(errorMessage(cause, 'Could not change the role.')),
      },
    );
  };

  const handleRemove = () => {
    if (removing === null) return;
    setRemoveError(null);
    removeMember.mutate(
      { workspaceId, userId: removing.user_id },
      {
        onSuccess: () => {
          toast.success(`${removing.display_name} removed from the workspace`);
          setRemoving(null);
        },
        onError: (cause) => setRemoveError(errorMessage(cause, 'Could not remove the member.')),
      },
    );
  };

  return (
    <PageLayout
      title={`${data.name} settings`}
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-2">
          <Badge variant="neutral">{roleLabel(data.role)}</Badge>
          <span>Workspace administration</span>
        </span>
      }
      breadcrumbs={
        <Breadcrumbs
          items={[
            { label: 'My Projects', to: '/' },
            { label: data.name, to: `/workspaces/${workspaceId}/settings` },
            { label: 'Settings' },
          ]}
        />
      }
    >
      <div className="space-y-6">
        <WorkspaceDetailsForm
          key={`${data.name}-${data.description ?? ''}`}
          workspaceId={workspaceId}
          name={data.name}
          description={data.description}
          canManage={canManage}
        />
        <MembersSection
          title="Members"
          description="People with access to this workspace and their roles."
          members={members.data?.items}
          loading={members.isLoading}
          error={members.isError ? members.error : undefined}
          onRetry={() => void members.refetch()}
          actorRole={data.role}
          currentUserId={me.data?.id}
          onRoleChange={handleRoleChange}
          onRemove={(member) => {
            setRemoveError(null);
            setRemoving(member);
          }}
          busy={updateMember.isPending || removeMember.isPending}
          emptyMessage="No members yet"
          addAction={
            canManage ? (
              <Button type="button" className="touch-target" onClick={() => setAddOpen(true)}>
                Add member
              </Button>
            ) : undefined
          }
        />
        <GuestsSection workspace={data} />
      </div>
      {addOpen ? (
        <AddMemberDialog
          title="Add workspace member"
          description="Add an existing user account to this workspace."
          userOptions={
            me.data?.is_instance_admin === true
              ? adminUsers.data?.items.map((user) => ({
                  value: String(user.id),
                  label: `${user.display_name} (@${user.username})`,
                }))
              : undefined
          }
          roles={grantable}
          onSubmit={(userId, role) =>
            addMember.mutateAsync({ workspaceId, payload: { user_id: userId, role } })
          }
          onClose={() => setAddOpen(false)}
        />
      ) : null}
      {removing !== null ? (
        <ConfirmDialog
          open
          title={`Remove ${removing.display_name}?`}
          description={
            removing.user_id === me.data?.id
              ? 'You will leave this workspace and lose access to its projects; your project memberships in it are removed too.'
              : 'They lose access to every project in this workspace, and their project memberships in it are removed too.'
          }
          confirmLabel="Remove member"
          variant="danger"
          loading={removeMember.isPending}
          error={
            removeError !== null ? (
              <Alert variant="error" role="alert">
                {removeError}
              </Alert>
            ) : undefined
          }
          onConfirm={handleRemove}
          onCancel={() => setRemoving(null)}
        />
      ) : null}
    </PageLayout>
  );
}

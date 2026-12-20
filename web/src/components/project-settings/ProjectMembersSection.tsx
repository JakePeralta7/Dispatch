import { Alert, Button, ConfirmDialog } from '@ui';
import { useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type ProjectRead,
  useAddProjectMember,
  useMe,
  useProjectMembers,
  useRemoveProjectMember,
  useUpdateProjectMember,
  useWorkspaceMembers,
} from '../../api/hooks';
import { assignableRoles, roleLabel } from '../../features/admin/roles';
import { AddMemberDialog } from '../admin/AddMemberDialog';
import { type MemberRow, MembersSection } from '../admin/MembersSection';

/** Project membership: roles for existing members, add from the workspace. */
export function ProjectMembersSection({ project }: { project: ProjectRead }) {
  const me = useMe();
  const grantable = assignableRoles(project.role);
  const canManage = grantable.length > 0;
  const members = useProjectMembers(project.id);
  // Only admins can add members; everyone else gets a guaranteed 404 here
  // (project-only members are not workspace members), so do not ask.
  const workspaceMembers = useWorkspaceMembers(project.workspace_id, canManage);
  const addMember = useAddProjectMember();
  const updateMember = useUpdateProjectMember();
  const removeMember = useRemoveProjectMember();
  const [addOpen, setAddOpen] = useState(false);
  const [removing, setRemoving] = useState<MemberRow | null>(null);
  const [removeError, setRemoveError] = useState<string | null>(null);

  const memberIds = new Set((members.data?.items ?? []).map((member) => member.user_id));
  // The workspace member list can itself be 404 for a project-only member;
  // the dialog then falls back to the numeric user id.
  const candidates = workspaceMembers.data?.items
    .filter((candidate) => !memberIds.has(candidate.user_id))
    .map((candidate) => ({
      value: String(candidate.user_id),
      label: `${candidate.display_name} (@${candidate.username})`,
    }));

  const handleRoleChange = (member: MemberRow, role: (typeof grantable)[number]) => {
    updateMember.mutate(
      { projectId: project.id, userId: member.user_id, payload: { role } },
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
      { projectId: project.id, userId: removing.user_id },
      {
        onSuccess: () => {
          toast.success(`${removing.display_name} removed from the project`);
          setRemoving(null);
        },
        onError: (cause) => setRemoveError(errorMessage(cause, 'Could not remove the member.')),
      },
    );
  };

  return (
    <>
      <MembersSection
        title="Project members"
        description="Who can open this project, and with which role."
        members={members.data?.items}
        loading={members.isLoading}
        error={members.isError ? members.error : undefined}
        onRetry={() => void members.refetch()}
        actorRole={project.role}
        currentUserId={me.data?.id}
        onRoleChange={handleRoleChange}
        onRemove={(member) => {
          setRemoveError(null);
          setRemoving(member);
        }}
        busy={updateMember.isPending || removeMember.isPending}
        emptyMessage="No project members yet"
        addAction={
          canManage ? (
            <Button type="button" className="touch-target" onClick={() => setAddOpen(true)}>
              Add member
            </Button>
          ) : undefined
        }
      />
      {addOpen ? (
        <AddMemberDialog
          title="Add project member"
          description="Pick a workspace member and the role they should have in this project."
          userOptions={candidates}
          roles={grantable}
          onSubmit={(userId, role) =>
            addMember.mutateAsync({
              projectId: project.id,
              payload: { user_id: userId, role },
            })
          }
          onClose={() => setAddOpen(false)}
        />
      ) : null}
      {removing !== null ? (
        <ConfirmDialog
          open
          title={`Remove ${removing.display_name}?`}
          description="They lose access to this project unless they are a workspace admin or a member of another project."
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
    </>
  );
}

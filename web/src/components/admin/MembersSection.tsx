import { Badge, Button, type Column, DataTable, Select } from '@ui';
import type { ReactNode } from 'react';
import type { Role } from '../../api/types';
import {
  assignableRoles,
  canManageMember,
  ROLE_OPTIONS,
  roleLabel,
} from '../../features/admin/roles';

/** Shape shared by workspace and project member payloads. */
export interface MemberRow {
  user_id: number;
  username: string;
  display_name: string;
  role: Role;
  created_at: string;
}

interface MembersSectionProps {
  title: string;
  description: string;
  members: readonly MemberRow[] | undefined;
  loading: boolean;
  error: unknown;
  onRetry: () => void;
  /** The caller's effective role in this workspace/project. */
  actorRole: Role | undefined;
  /**
   * The caller's user id: their own row never offers a role change (the API
   * rejects it with 409 cannot_change_own_role) and removal is labelled as
   * leaving.
   */
  currentUserId?: number;
  onRoleChange: (member: MemberRow, role: Role) => void;
  onRemove: (member: MemberRow) => void;
  /** True while a role change or removal is in flight. */
  busy: boolean;
  addAction?: ReactNode;
  emptyMessage: string;
}

function joined(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleDateString();
}

/**
 * Member management shared by the workspace and project admin pages: a
 * responsive table with inline role selects (only for roles the caller may
 * manage) and remove buttons. Add is delegated to the page's dialog.
 */
export function MembersSection({
  title,
  description,
  members,
  loading,
  error,
  onRetry,
  actorRole,
  currentUserId,
  onRoleChange,
  onRemove,
  busy,
  addAction,
  emptyMessage,
}: MembersSectionProps) {
  const grantable = assignableRoles(actorRole);

  const roleCell = (member: MemberRow, view: 'table' | 'card') => {
    const isSelf = member.user_id === currentUserId;
    const options =
      !isSelf && canManageMember(actorRole, member.role)
        ? ROLE_OPTIONS.filter((option) => grantable.includes(option.value))
        : [];
    if (options.length === 0) {
      return <Badge variant="neutral">{roleLabel(member.role)}</Badge>;
    }
    return (
      <Select
        id={`member-role-${view}-${member.user_id}`}
        aria-label={`Role for ${member.display_name}`}
        value={member.role}
        disabled={busy}
        onChange={(event) => onRoleChange(member, event.target.value as Role)}
        className="max-w-44"
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </Select>
    );
  };

  const removeCell = (member: MemberRow) => {
    if (!canManageMember(actorRole, member.role)) return null;
    const isSelf = member.user_id === currentUserId;
    return (
      <Button
        type="button"
        variant="danger-outline"
        size="sm"
        className="touch-target"
        aria-label={isSelf ? `Leave ${member.display_name} (you)` : `Remove ${member.display_name}`}
        disabled={busy}
        onClick={() => onRemove(member)}
      >
        {isSelf ? 'Leave' : 'Remove'}
      </Button>
    );
  };

  const columns: Column<MemberRow>[] = [
    {
      id: 'name',
      header: 'Member',
      sortable: true,
      sortValue: (member) => member.display_name,
      cell: (member) => (
        <span className="flex flex-col">
          <span className="font-medium text-fg">{member.display_name}</span>
          <span className="text-caption text-fg-muted">@{member.username}</span>
        </span>
      ),
    },
    { id: 'role', header: 'Role', cell: (member) => roleCell(member, 'table') },
    { id: 'joined', header: 'Joined', cell: (member) => joined(member.created_at) },
    { id: 'actions', header: 'Actions', cell: removeCell },
  ];

  return (
    <section aria-labelledby="members-heading" className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="members-heading" className="text-lg font-semibold text-fg">
            {title}
          </h2>
          <p className="text-sm text-fg-muted">{description}</p>
        </div>
        {addAction}
      </div>
      <DataTable
        columns={columns}
        data={members ? [...members] : []}
        keyExtractor={(member) => member.user_id}
        loading={loading}
        error={error}
        onRetry={onRetry}
        caption={title}
        emptyMessage={emptyMessage}
        pageSize={20}
        renderCard={(member) => (
          <div className="space-y-2 px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-fg">{member.display_name}</span>
              <span className="text-fg-muted">@{member.username}</span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {roleCell(member, 'card')}
              {removeCell(member)}
            </div>
          </div>
        )}
      />
    </section>
  );
}

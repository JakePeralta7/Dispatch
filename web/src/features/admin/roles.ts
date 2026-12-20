import type { Role } from '../../api/types';

/**
 * Membership role rules mirrored from app.services.authz: the role scale is
 * viewer < member < admin < owner, and a caller may only grant or touch roles
 * strictly below their own rank (owners may additionally manage owners).
 */
export const ROLE_RANK: Record<Role, number> = {
  viewer: 0,
  member: 1,
  admin: 2,
  owner: 3,
};

export const ROLE_OPTIONS: ReadonlyArray<{ value: Role; label: string }> = [
  { value: 'viewer', label: 'Viewer' },
  { value: 'member', label: 'Member' },
  { value: 'admin', label: 'Admin' },
  { value: 'owner', label: 'Owner' },
];

export function roleLabel(role: string): string {
  return ROLE_OPTIONS.find((option) => option.value === role)?.label ?? role;
}

/** Roles the actor may grant; empty means membership management is hidden. */
export function assignableRoles(actorRole: Role | undefined): Role[] {
  if (actorRole === 'owner') return ['viewer', 'member', 'admin', 'owner'];
  if (actorRole === 'admin') return ['viewer', 'member'];
  return [];
}

/** Whether the actor may change or remove this member (rank gate). */
export function canManageMember(actorRole: Role | undefined, currentRole: Role): boolean {
  if (actorRole === 'owner') return true;
  if (actorRole === 'admin') return ROLE_RANK[currentRole] < ROLE_RANK.admin;
  return false;
}

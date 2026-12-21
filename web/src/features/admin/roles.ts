import type { Role } from '../../api/types';

/**
 * Membership role rules mirrored from app.services.authz: the role scale is
 * guest < viewer < commenter < member < admin < owner. A caller may only
 * grant or touch roles strictly below their own rank (owners may additionally
 * manage owners). "commenter" is a project grant and "guest" a workspace
 * membership; the shared union keeps one label/rank table.
 */
export const ROLE_RANK: Record<Role, number> = {
  guest: -1,
  viewer: 0,
  commenter: 1,
  member: 2,
  admin: 3,
  owner: 4,
};

export const ROLE_OPTIONS: ReadonlyArray<{ value: Role; label: string }> = [
  { value: 'guest', label: 'Guest' },
  { value: 'viewer', label: 'Viewer' },
  { value: 'commenter', label: 'Commenter' },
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

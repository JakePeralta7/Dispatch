import type { NavItem } from '@ui';
import { useCallback, useEffect, useLayoutEffect, useState } from 'react';

/** A sidebar section: the visible heading plus the links it owns. */
export interface NavGroup {
  id: string;
  label: string;
  items: NavItem[];
}

/** Versioned so a future nav shape can change without reading stale state. */
export const NAV_GROUPS_STORAGE_KEY = 'dispatch:nav-groups:v1';

/**
 * The group owning the current location. The longest matching item path wins,
 * so the '/' item never shadows a more specific route like '/my-tasks'.
 */
export function activeNavGroupId(groups: NavGroup[], pathname: string): string | null {
  let match: { groupId: string; length: number } | null = null;
  for (const group of groups) {
    for (const item of group.items) {
      const prefix = item.path === '/' ? '/' : `${item.path.replace(/\/+$/, '')}/`;
      if (
        (pathname === item.path || pathname.startsWith(prefix)) &&
        (!match || item.path.length > match.length)
      ) {
        match = { groupId: group.id, length: item.path.length };
      }
    }
  }
  return match?.groupId ?? null;
}

/**
 * Reads the persisted expanded-group ids. Returns null for a missing or
 * malformed value; non-string entries are dropped. When `knownIds` is given,
 * ids outside it are dropped too -- callers omit it while role-dependent
 * groups (Administration) are still loading so saved state is not pruned
 * before the groups exist.
 */
export function parseExpandedGroups(
  raw: string | null,
  knownIds?: readonly string[],
): string[] | null {
  if (!raw) return null;
  try {
    const value: unknown = JSON.parse(raw);
    if (!Array.isArray(value)) return null;
    const known = knownIds ? new Set(knownIds) : null;
    const ids = value.filter(
      (entry): entry is string => typeof entry === 'string' && (known === null || known.has(entry)),
    );
    return [...new Set(ids)];
  } catch {
    return null;
  }
}

export function serializeExpandedGroups(ids: Iterable<string>): string {
  return JSON.stringify([...new Set(ids)].sort());
}

function readStored(key: string): string | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage.getItem(key);
  } catch {
    return null;
  }
}

function persist(key: string, value: string): void {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(key, value);
  } catch {
    // Storage can be unavailable (private mode, disabled cookies); the nav still works.
  }
}

function sameIds(a: ReadonlySet<string>, b: ReadonlySet<string>): boolean {
  if (a.size !== b.size) return false;
  for (const id of a) {
    if (!b.has(id)) return false;
  }
  return true;
}

export interface NavGroupExpansionOptions {
  /**
   * False while auth/role data is still loading. Until it is true the hook
   * neither prunes stored ids nor persists, because the Administration group
   * may not exist yet.
   */
  ready?: boolean;
}

/**
 * Expanded/collapsed state for the grouped sidebar. First visit expands only
 * the active group; later visits restore the user's choices, and navigating
 * into a group always reveals it. Stored state is merged with (not replaced
 * by) the groups once they are known.
 */
export function useNavGroupExpansion(
  groups: NavGroup[],
  pathname: string,
  { ready = true }: NavGroupExpansionOptions = {},
) {
  const groupIdsKey = JSON.stringify(groups.map((group) => group.id));
  const activeGroupId = activeNavGroupId(groups, pathname);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => {
    const stored = parseExpandedGroups(readStored(NAV_GROUPS_STORAGE_KEY));
    const initial = new Set(stored ?? []);
    // Only trust the current groups once role data is resolved; before that
    // the root '/' item would make Work the active group on admin routes.
    if (ready && activeGroupId) initial.add(activeGroupId);
    return initial;
  });

  // Runs before paint so a stored set that lacks the active group never
  // flashes collapsed. Re-runs on every pathname change, which also reopens
  // the group when navigating within it after a deliberate collapse.
  // biome-ignore lint/correctness/useExhaustiveDependencies: pathname is intentional -- every navigation should reveal the group owning the new route, even within the same group.
  useLayoutEffect(() => {
    if (!ready) return;
    const known = new Set(JSON.parse(groupIdsKey) as string[]);
    setExpanded((current) => {
      const next = new Set<string>();
      for (const id of current) {
        if (known.has(id)) next.add(id);
      }
      if (activeGroupId) next.add(activeGroupId);
      return sameIds(current, next) ? current : next;
    });
  }, [ready, activeGroupId, pathname, groupIdsKey]);

  // Never write while groups are still loading: that would erase a saved
  // Administration expansion before the admin role is known.
  useEffect(() => {
    if (!ready) return;
    const known = new Set(JSON.parse(groupIdsKey) as string[]);
    persist(
      NAV_GROUPS_STORAGE_KEY,
      serializeExpandedGroups([...expanded].filter((id) => known.has(id))),
    );
  }, [expanded, ready, groupIdsKey]);

  const toggleGroup = useCallback((groupId: string) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(groupId)) next.delete(groupId);
      else next.add(groupId);
      return next;
    });
  }, []);

  return { expanded, toggleGroup, activeGroupId };
}

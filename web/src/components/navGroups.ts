import type { NavItem } from '@ui';
import { useCallback, useEffect, useState } from 'react';

/** A sidebar section: the visible heading plus the links it owns. */
export interface NavGroup {
  id: string;
  label: string;
  items: NavItem[];
}

/** Versioned so a future nav shape can change without reading stale state. */
export const NAV_GROUPS_STORAGE_KEY = 'dispatch:nav-groups:v1';

/** Pseudo NavItem paths carrying a group toggle through the shared Nav renderer. */
export const NAV_GROUP_PREFIX = '#nav-group:';

export function navGroupToggleId(groupId: string): string {
  return `dispatch-nav-group-${groupId}-toggle`;
}

export function navItemDomId(path: string): string {
  const slug = path.replace(/[^a-z0-9]+/gi, '-').replace(/^-+|-+$/g, '') || 'root';
  return `dispatch-nav-item-${slug}`;
}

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
 * malformed value, and drops ids that no longer exist, so bad storage can
 * never leave the sidebar in an unusable state.
 */
export function parseExpandedGroups(
  raw: string | null,
  knownIds: readonly string[],
): string[] | null {
  if (!raw) return null;
  try {
    const value: unknown = JSON.parse(raw);
    if (!Array.isArray(value)) return null;
    const known = new Set(knownIds);
    const ids = value.filter(
      (entry): entry is string => typeof entry === 'string' && known.has(entry),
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

/**
 * Expanded/collapsed state for the grouped sidebar. First visit expands only
 * the active group; later visits restore the user's choices, and navigating
 * into a group always reveals it.
 */
export function useNavGroupExpansion(groups: NavGroup[], pathname: string) {
  const groupIds = groups.map((group) => group.id);
  const activeGroupId = activeNavGroupId(groups, pathname);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => {
    const stored = parseExpandedGroups(readStored(NAV_GROUPS_STORAGE_KEY), groupIds);
    return new Set(stored ?? (activeGroupId ? [activeGroupId] : []));
  });

  useEffect(() => {
    if (!activeGroupId) return;
    setExpanded((current) =>
      current.has(activeGroupId) ? current : new Set(current).add(activeGroupId),
    );
  }, [activeGroupId]);

  useEffect(() => {
    persist(NAV_GROUPS_STORAGE_KEY, serializeExpandedGroups(expanded));
  }, [expanded]);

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

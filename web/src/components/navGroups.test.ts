import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  activeNavGroupId,
  NAV_GROUPS_STORAGE_KEY,
  type NavGroup,
  parseExpandedGroups,
  serializeExpandedGroups,
  useNavGroupExpansion,
} from './navGroups';

const icon = () => null;

const groups: NavGroup[] = [
  {
    id: 'work',
    label: 'Work',
    items: [
      { path: '/', label: 'Home', icon },
      { path: '/my-tasks', label: 'My Tasks', icon },
    ],
  },
  {
    id: 'planning',
    label: 'Planning',
    items: [{ path: '/goals', label: 'Goals', icon }],
  },
];

const groupsWithAdmin: NavGroup[] = [
  ...groups,
  {
    id: 'administration',
    label: 'Administration',
    items: [{ path: '/users', label: 'Users', icon }],
  },
];

beforeEach(() => localStorage.clear());

describe('activeNavGroupId', () => {
  it('matches exact paths and nested sections', () => {
    expect(activeNavGroupId(groups, '/')).toBe('work');
    expect(activeNavGroupId(groups, '/my-tasks')).toBe('work');
    expect(activeNavGroupId(groups, '/my-tasks/42')).toBe('work');
    expect(activeNavGroupId(groups, '/goals')).toBe('planning');
  });

  it('lets the longest item path win so / never shadows a specific route', () => {
    const withOverlap: NavGroup[] = [
      { id: 'root', label: 'Root', items: [{ path: '/', label: 'Home', icon }] },
      {
        id: 'settings',
        label: 'Settings',
        items: [{ path: '/settings', label: 'Settings', icon }],
      },
    ];
    expect(activeNavGroupId(withOverlap, '/settings/security')).toBe('settings');
    expect(activeNavGroupId(withOverlap, '/unknown')).toBe('root');
  });

  it('returns null when no item matches', () => {
    expect(activeNavGroupId([], '/elsewhere')).toBeNull();
    expect(activeNavGroupId([groups[1]], '/elsewhere')).toBeNull();
  });
});

describe('parseExpandedGroups', () => {
  const known = ['work', 'planning'];

  it('keeps known string ids and drops everything else', () => {
    expect(parseExpandedGroups(JSON.stringify(['planning', 'bogus', 3, null]), known)).toEqual([
      'planning',
    ]);
  });

  it('returns null for missing, malformed or non-array values', () => {
    expect(parseExpandedGroups(null, known)).toBeNull();
    expect(parseExpandedGroups('not-json', known)).toBeNull();
    expect(parseExpandedGroups('{"work":true}', known)).toBeNull();
  });

  it('keeps every string id when the known groups are omitted', () => {
    expect(parseExpandedGroups(JSON.stringify(['administration', 'bogus', 3]))).toEqual([
      'administration',
      'bogus',
    ]);
  });
});

describe('serializeExpandedGroups', () => {
  it('deduplicates and sorts ids for a stable stored value', () => {
    expect(serializeExpandedGroups(['planning', 'work', 'planning'])).toBe('["planning","work"]');
  });
});

describe('useNavGroupExpansion', () => {
  it('expands only the active group on first visit', () => {
    const { result } = renderHook(() => useNavGroupExpansion(groups, '/goals'));
    expect([...result.current.expanded]).toEqual(['planning']);
  });

  it('restores persisted groups and persists toggles', () => {
    localStorage.setItem(NAV_GROUPS_STORAGE_KEY, JSON.stringify(['planning']));
    const { result } = renderHook(() => useNavGroupExpansion(groups, '/goals'));
    expect([...result.current.expanded].sort()).toEqual(['planning']);

    act(() => result.current.toggleGroup('work'));
    expect(JSON.parse(localStorage.getItem(NAV_GROUPS_STORAGE_KEY) ?? '[]')).toEqual([
      'planning',
      'work',
    ]);

    act(() => result.current.toggleGroup('planning'));
    expect(JSON.parse(localStorage.getItem(NAV_GROUPS_STORAGE_KEY) ?? '[]')).toEqual(['work']);
  });

  it('keeps stored ids while groups load and merges them once ready', () => {
    localStorage.setItem(NAV_GROUPS_STORAGE_KEY, JSON.stringify(['administration']));
    const { result, rerender } = renderHook(
      ({ currentGroups, ready }: { currentGroups: NavGroup[]; ready: boolean }) =>
        useNavGroupExpansion(currentGroups, '/users', { ready }),
      { initialProps: { currentGroups: groups, ready: false } },
    );

    // Administration is not in `groups` yet, but the saved id is preserved and
    // nothing is persisted while the role is unknown.
    expect(result.current.expanded.has('administration')).toBe(true);
    expect(localStorage.getItem(NAV_GROUPS_STORAGE_KEY)).toBe(JSON.stringify(['administration']));

    rerender({ currentGroups: groupsWithAdmin, ready: true });
    expect(result.current.expanded.has('administration')).toBe(true);
    // '/' must not have made Work active while /users was the real route.
    expect(result.current.expanded.has('work')).toBe(false);
    expect(JSON.parse(localStorage.getItem(NAV_GROUPS_STORAGE_KEY) ?? '[]')).toEqual([
      'administration',
    ]);
  });

  it('re-expands the active group after navigating within it', () => {
    const { result, rerender } = renderHook(
      ({ pathname }: { pathname: string }) => useNavGroupExpansion(groups, pathname),
      { initialProps: { pathname: '/goals' } },
    );
    act(() => result.current.toggleGroup('planning'));
    expect(result.current.expanded.has('planning')).toBe(false);

    rerender({ pathname: '/goals/42' });
    expect(result.current.expanded.has('planning')).toBe(true);
  });

  it('keeps working when localStorage throws', () => {
    const getItem = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('storage blocked');
    });
    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('storage blocked');
    });
    try {
      const { result } = renderHook(() => useNavGroupExpansion(groups, '/goals'));
      expect([...result.current.expanded]).toEqual(['planning']);
      act(() => result.current.toggleGroup('work'));
      expect(result.current.expanded.has('work')).toBe(true);
    } finally {
      getItem.mockRestore();
      setItem.mockRestore();
    }
  });

  it('auto-expands the active group when the pathname changes', () => {
    const { result, rerender } = renderHook(
      ({ pathname }: { pathname: string }) => useNavGroupExpansion(groups, pathname),
      { initialProps: { pathname: '/' } },
    );
    expect([...result.current.expanded]).toEqual(['work']);

    // Collapsing the current group sticks until the next navigation...
    act(() => result.current.toggleGroup('work'));
    expect(result.current.expanded.has('work')).toBe(false);

    // ...at which point the destination group is revealed.
    rerender({ pathname: '/goals' });
    expect(result.current.expanded.has('planning')).toBe(true);
  });
});

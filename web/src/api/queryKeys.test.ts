import { describe, expect, it } from 'vitest';
import * as hooks from './hooks';
import * as keys from './queryKeys';

/**
 * Characterization: every TanStack Query key keeps its exact literal shape,
 * and ./hooks re-exports the same binding as the leaf ./queryKeys owner. The
 * shapes were first pinned through ./hooks before the extraction.
 *
 * The shape rows stay in one table-driven case: `expect(actual, name)` keeps
 * the per-row failure message the former one-case-per-key layout provided.
 */
const shapes: ReadonlyArray<readonly [string, unknown, unknown]> = [
  ['healthzQueryKey', keys.healthzQueryKey, ['healthz']],
  ['setupStatusQueryKey', keys.setupStatusQueryKey, ['setup-status']],
  ['meQueryKey', keys.meQueryKey, ['me']],
  ['adminUsersQueryKey', keys.adminUsersQueryKey, ['admin-users']],
  ['oidcConfigQueryKey', keys.oidcConfigQueryKey, ['oidc-config']],
  ['csrfQueryKey', keys.csrfQueryKey, ['csrf']],
  ['myProjectsQueryKey', keys.myProjectsQueryKey, ['my-projects']],
  ['projectQueryKey(7)', keys.projectQueryKey(7), ['project', 7]],
  ['projectBoardsQueryKey(7)', keys.projectBoardsQueryKey(7), ['project-boards', 7]],
  ['boardColumnsQueryKey(7)', keys.boardColumnsQueryKey(7), ['board-columns', 7]],
  ['boardColumnsQueryKey(7, null)', keys.boardColumnsQueryKey(7, null), ['board-columns', 7]],
  ['boardColumnsQueryKey(7, 3)', keys.boardColumnsQueryKey(7, 3), ['board-columns', 7, 3]],
  ['projectTasksQueryKey(7)', keys.projectTasksQueryKey(7), ['project-tasks', 7]],
  [
    'projectTasksQueryKey(7, open)',
    keys.projectTasksQueryKey(7, 'open'),
    ['project-tasks', 7, 'open'],
  ],
  ['projectMembersQueryKey(7)', keys.projectMembersQueryKey(7), ['project-members', 7]],
  ['myTasksQueryKey(7)', keys.myTasksQueryKey(7), ['my-tasks', 7]],
  ['workspacesQueryKey', keys.workspacesQueryKey, ['workspaces']],
  ['taskDetailQueryKey(5)', keys.taskDetailQueryKey(5), ['task-detail', 5]],
  ['taskDetailPrefixQueryKey', keys.taskDetailPrefixQueryKey, ['task-detail']],
  ['taskCommentsQueryKey(5)', keys.taskCommentsQueryKey(5), ['task-comments', 5]],
  ['taskActivityQueryKey(5)', keys.taskActivityQueryKey(5), ['task-activity', 5]],
  ['taskAttachmentsQueryKey(5)', keys.taskAttachmentsQueryKey(5), ['task-attachments', 5]],
  ['workspaceTagsQueryKey(2)', keys.workspaceTagsQueryKey(2), ['workspace-tags', 2]],
  ['searchQueryKey(abc)', keys.searchQueryKey('abc'), ['search', 'abc']],
  ['savedFiltersQueryKey', keys.savedFiltersQueryKey, ['saved-filters']],
  ['inboxQueryKey', keys.inboxQueryKey, ['inbox']],
  ['apiTokensQueryKey', keys.apiTokensQueryKey, ['api-tokens']],
  ['settingsQueryKey', keys.settingsQueryKey, ['settings']],
];

describe('query key shapes', () => {
  it('keeps every literal key shape', () => {
    for (const [name, actual, expected] of shapes) {
      expect(actual, name).toEqual(expected);
    }
  });
});

describe('hooks re-exports', () => {
  it('re-exports every key with unchanged identity', () => {
    expect(hooks.healthzQueryKey).toBe(keys.healthzQueryKey);
    expect(hooks.setupStatusQueryKey).toBe(keys.setupStatusQueryKey);
    expect(hooks.meQueryKey).toBe(keys.meQueryKey);
    expect(hooks.adminUsersQueryKey).toBe(keys.adminUsersQueryKey);
    expect(hooks.oidcConfigQueryKey).toBe(keys.oidcConfigQueryKey);
    expect(hooks.csrfQueryKey).toBe(keys.csrfQueryKey);
    expect(hooks.myProjectsQueryKey).toBe(keys.myProjectsQueryKey);
    expect(hooks.projectQueryKey).toBe(keys.projectQueryKey);
    expect(hooks.projectBoardsQueryKey).toBe(keys.projectBoardsQueryKey);
    expect(hooks.boardColumnsQueryKey).toBe(keys.boardColumnsQueryKey);
    expect(hooks.projectTasksQueryKey).toBe(keys.projectTasksQueryKey);
    expect(hooks.projectMembersQueryKey).toBe(keys.projectMembersQueryKey);
    expect(hooks.myTasksQueryKey).toBe(keys.myTasksQueryKey);
    expect(hooks.workspacesQueryKey).toBe(keys.workspacesQueryKey);
    expect(hooks.taskDetailQueryKey).toBe(keys.taskDetailQueryKey);
    expect(hooks.taskDetailPrefixQueryKey).toBe(keys.taskDetailPrefixQueryKey);
    expect(hooks.taskCommentsQueryKey).toBe(keys.taskCommentsQueryKey);
    expect(hooks.taskActivityQueryKey).toBe(keys.taskActivityQueryKey);
    expect(hooks.taskAttachmentsQueryKey).toBe(keys.taskAttachmentsQueryKey);
    expect(hooks.workspaceTagsQueryKey).toBe(keys.workspaceTagsQueryKey);
    expect(hooks.searchQueryKey).toBe(keys.searchQueryKey);
    expect(hooks.savedFiltersQueryKey).toBe(keys.savedFiltersQueryKey);
    expect(hooks.inboxQueryKey).toBe(keys.inboxQueryKey);
    expect(hooks.apiTokensQueryKey).toBe(keys.apiTokensQueryKey);
    expect(hooks.settingsQueryKey).toBe(keys.settingsQueryKey);
  });
});

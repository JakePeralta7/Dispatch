import { describe, expect, it } from 'vitest';
import * as keys from './hooks';

/**
 * Characterization: every TanStack Query key keeps its exact literal shape.
 * During the extraction this pins the values through ./hooks (the historical
 * owner) and afterwards through ./queryKeys (the leaf owner).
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
  for (const [name, actual, expected] of shapes) {
    it(`${name} keeps its literal key`, () => {
      expect(actual).toEqual(expected);
    });
  }
});

import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import { errorBody, installFetchStub, makeUser, parseBody, setCsrfCookie } from '../test/fetchStub';

const ISO = '2026-01-01T00:00:00Z';

function makeProject(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    workspace_id: 1,
    name: 'Alpha Project',
    slug: 'alpha',
    key_prefix: 'DSP',
    description: 'Alpha work',
    is_archived: false,
    dependency_enforcement: 'warn',
    role: 'owner',
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

function makeStatus(overrides: Record<string, unknown> = {}) {
  return {
    id: 10,
    project_id: 1,
    name: 'Todo',
    color: 'gray',
    position_key: 'a',
    category: 'todo',
    wip_limit: null,
    is_default: true,
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

function makeBoard(overrides: Record<string, unknown> = {}) {
  return {
    id: 7,
    project_id: 1,
    name: 'Board',
    is_default: true,
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

function makeMember(overrides: Record<string, unknown> = {}) {
  return {
    user_id: 9,
    username: 'alice',
    display_name: 'Alice Lee',
    role: 'owner',
    created_at: ISO,
    ...overrides,
  };
}

function makeWorkspace(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    name: 'Acme',
    slug: 'acme',
    description: null,
    role: 'owner',
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

interface StubOptions {
  role?: string;
  workspaceRole?: string;
  archived?: boolean;
  projectStatus?: number;
  patchStatus?: number;
  patchError?: ReturnType<typeof errorBody>;
  statusDeleteStatus?: number;
  statusDeleteError?: ReturnType<typeof errorBody>;
  statuses?: Record<string, unknown>[];
  boards?: Record<string, unknown>[];
  projectMembers?: Record<string, unknown>[];
  workspaceMembers?: Record<string, unknown>[];
}

function stubProjectSettings(options: StubOptions = {}) {
  const captured: {
    projectPatches: Record<string, unknown>[];
    projectArchives: number;
    projectDeletes: number;
    memberPosts: Record<string, unknown>[];
    memberPatches: { url: string; body: Record<string, unknown> }[];
    memberDeletes: string[];
    statusPosts: Record<string, unknown>[];
    statusPatches: { url: string; body: Record<string, unknown> }[];
    statusDeletes: string[];
    boardPosts: Record<string, unknown>[];
    boardPatches: { url: string; body: Record<string, unknown> }[];
    boardDeletes: string[];
  } = {
    projectPatches: [],
    projectArchives: 0,
    projectDeletes: 0,
    memberPosts: [],
    memberPatches: [],
    memberDeletes: [],
    statusPosts: [],
    statusPatches: [],
    statusDeletes: [],
    boardPosts: [],
    boardPatches: [],
    boardDeletes: [],
  };
  const statuses = options.statuses ?? [
    makeStatus(),
    makeStatus({
      id: 20,
      name: 'Doing',
      category: 'in_progress',
      position_key: 'b',
      is_default: false,
      wip_limit: 1,
    }),
    makeStatus({ id: 30, name: 'Done', category: 'done', position_key: 'c', is_default: false }),
  ];

  installFetchStub({
    '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': () => ({ body: makeUser() }),
    '/projects/1/statuses': (init, url) => {
      const method = init.method ?? 'GET';
      if (/\/statuses\/\d+$/.test(url)) {
        if (method === 'DELETE') {
          captured.statusDeletes.push(url);
          if (options.statusDeleteStatus !== undefined) {
            return {
              status: options.statusDeleteStatus,
              body: options.statusDeleteError ?? errorBody('status_in_use', 'Status in use.'),
            };
          }
          return { status: 204 };
        }
        const body = parseBody(init);
        // Mirror app/services/anchors.py: two anchor fields with one null is
        // BOTH_ANCHORS_ONE_NONE -> 422 invalid_position.
        const hasAfter = 'after_status_id' in body;
        const hasBefore = 'before_status_id' in body;
        if (
          hasAfter &&
          hasBefore &&
          (body.after_status_id === null || body.before_status_id === null)
        ) {
          return { status: 422, body: errorBody('invalid_position', 'Position is ambiguous.') };
        }
        captured.statusPatches.push({ url, body });
        return { body: makeStatus(body) };
      }
      if (method === 'POST') {
        const body = parseBody(init);
        captured.statusPosts.push(body);
        return {
          status: 201,
          body: makeStatus({ id: 40, ...body, is_default: Boolean(body.is_default) }),
        };
      }
      return { body: { items: statuses } };
    },
    '/projects/1/boards': (init, url) => {
      const method = init.method ?? 'GET';
      if (/\/boards\/\d+$/.test(url)) {
        if (method === 'DELETE') {
          captured.boardDeletes.push(url);
          return { status: 204 };
        }
        captured.boardPatches.push({ url, body: parseBody(init) });
        return { body: makeBoard({ ...parseBody(init) }) };
      }
      if (method === 'POST') {
        const body = parseBody(init);
        captured.boardPosts.push(body);
        return { status: 201, body: makeBoard({ id: 8, ...body }) };
      }
      return { body: { items: options.boards ?? [makeBoard()] } };
    },
    '/projects/1/members': (init, url) => {
      const method = init.method ?? 'GET';
      if (/\/members\/\d+$/.test(url)) {
        if (method === 'DELETE') {
          captured.memberDeletes.push(url);
          return { status: 204 };
        }
        captured.memberPatches.push({ url, body: parseBody(init) });
        return { body: makeMember({ ...parseBody(init) }) };
      }
      if (method === 'POST') {
        const body = parseBody(init);
        captured.memberPosts.push(body);
        return {
          status: 201,
          body: makeMember({ user_id: Number(body.user_id), role: body.role }),
        };
      }
      return { body: { items: options.projectMembers ?? [makeMember()] } };
    },
    '/workspaces/1/members': () => ({
      body: {
        items: options.workspaceMembers ?? [
          makeMember({ user_id: 9, display_name: 'Alice Lee' }),
          makeMember({ user_id: 11, username: 'bob', display_name: 'Bob Ray', role: 'member' }),
        ],
      },
    }),
    '/projects/1/archive': (init) => {
      captured.projectArchives += 1;
      expect(init.method ?? 'GET').toBe('POST');
      return { body: makeProject({ is_archived: true }) };
    },
    '/projects/1': (init) => {
      const method = init.method ?? 'GET';
      if (method === 'PATCH') {
        const body = parseBody(init);
        captured.projectPatches.push(body);
        if (options.patchStatus !== undefined) {
          return {
            status: options.patchStatus,
            body: options.patchError ?? errorBody('forbidden', 'Forbidden.'),
          };
        }
        return { body: makeProject({ ...body }) };
      }
      if (method === 'DELETE') {
        captured.projectDeletes += 1;
        return { status: 204 };
      }
      if (options.projectStatus !== undefined) {
        return {
          status: options.projectStatus,
          body: errorBody('not_found', 'Project not found.'),
        };
      }
      return {
        body: makeProject({
          role: options.role ?? 'owner',
          is_archived: options.archived === true,
          dependency_enforcement: 'warn',
        }),
      };
    },
    '/workspaces': () => ({
      body: { items: [makeWorkspace({ role: options.workspaceRole ?? 'owner' })] },
    }),
    '/projects': () => ({ body: { items: [] } }),
  });
  return captured;
}

function renderAt(path: string) {
  const router = createMemoryRouter(
    [
      {
        path: '*',
        element: (
          <ReactRouterUiProvider>
            <QueryClientProvider client={createQueryClient()}>
              <App />
            </QueryClientProvider>
          </ReactRouterUiProvider>
        ),
      },
    ],
    { initialEntries: [path] },
  );
  const view = render(<RouterProvider router={router} />);
  return { ...view, router };
}

async function findMembersTable() {
  return await screen.findByRole('table', { name: 'Project members' });
}

describe('ProjectSettingsPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('renders details, members, statuses and boards with the workspace link', async () => {
    stubProjectSettings();
    renderAt('/projects/1/settings');

    expect(
      await screen.findByRole('heading', { name: 'Alpha Project settings' }),
    ).toBeInTheDocument();
    expect(await screen.findByRole('list', { name: 'Statuses' })).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Boards' })).toBeInTheDocument();
    const table = await findMembersTable();
    expect(within(table).getByText('Alice Lee')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Workspace settings' })).toHaveAttribute(
      'href',
      '/workspaces/1/settings',
    );
  });

  it('renames the project and its description through PATCH /projects/1', async () => {
    const captured = stubProjectSettings();
    renderAt('/projects/1/settings');
    fireEvent.change(await screen.findByLabelText('Name'), {
      target: { value: 'Renamed Project' },
    });
    fireEvent.change(screen.getByLabelText('Description'), {
      target: { value: 'Updated description' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save project' }));

    await waitFor(() =>
      expect(captured.projectPatches).toEqual([
        { name: 'Renamed Project', description: 'Updated description' },
      ]),
    );
  });

  it('archives the project', async () => {
    const captured = stubProjectSettings();
    renderAt('/projects/1/settings');
    fireEvent.click(await screen.findByRole('button', { name: 'Archive project' }));
    await waitFor(() => expect(captured.projectArchives).toBe(1));
  });

  it('unarchives the project through PATCH is_archived=false', async () => {
    const captured = stubProjectSettings({ archived: true });
    renderAt('/projects/1/settings');
    fireEvent.click(await screen.findByRole('button', { name: 'Unarchive project' }));
    await waitFor(() => expect(captured.projectPatches).toEqual([{ is_archived: false }]));
  });

  it('deletes only after the typed confirmation and returns home', async () => {
    const captured = stubProjectSettings();
    renderAt('/projects/1/settings');
    fireEvent.click(await screen.findByRole('button', { name: 'Delete project' }));
    const dialog = await screen.findByRole('dialog');
    const confirm = within(dialog).getByRole('button', { name: 'Delete project' });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Type "Alpha Project" to confirm'), {
      target: { value: 'Alpha Project' },
    });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);

    await waitFor(() => expect(captured.projectDeletes).toBe(1));
    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
  });

  it('adds a workspace member to the project', async () => {
    const captured = stubProjectSettings({
      projectMembers: [
        makeMember({ user_id: 10, username: 'mina', display_name: 'Mina Park', role: 'member' }),
      ],
    });
    renderAt('/projects/1/settings');
    await findMembersTable();
    fireEvent.click(screen.getByRole('button', { name: 'Add member' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('User'), { target: { value: '11' } });
    fireEvent.change(within(dialog).getByLabelText('Role'), { target: { value: 'viewer' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add member' }));

    await waitFor(() => expect(captured.memberPosts).toEqual([{ user_id: 11, role: 'viewer' }]));
  });

  it('changes a member role and removes another member', async () => {
    const captured = stubProjectSettings({
      projectMembers: [
        makeMember({ user_id: 9, display_name: 'Alice Lee', role: 'member' }),
        makeMember({ user_id: 10, username: 'mina', display_name: 'Mina Park', role: 'viewer' }),
      ],
    });
    renderAt('/projects/1/settings');
    const table = within(await findMembersTable());
    fireEvent.change(await table.findByLabelText('Role for Alice Lee'), {
      target: { value: 'admin' },
    });
    await waitFor(() =>
      expect(captured.memberPatches).toEqual([
        { url: '/api/v1/projects/1/members/9', body: { role: 'admin' } },
      ]),
    );

    fireEvent.click(await table.findByRole('button', { name: 'Remove Mina Park' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove member' }));
    await waitFor(() => expect(captured.memberDeletes).toEqual(['/api/v1/projects/1/members/10']));
  });

  it('creates a status with category, WIP limit and default flag', async () => {
    const captured = stubProjectSettings();
    renderAt('/projects/1/settings');
    fireEvent.click(await screen.findByRole('button', { name: 'New status' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'QA' } });
    fireEvent.change(within(dialog).getByLabelText('Category'), { target: { value: 'done' } });
    fireEvent.change(within(dialog).getByLabelText('WIP limit (optional)'), {
      target: { value: '5' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create status' }));

    await waitFor(() =>
      expect(captured.statusPosts).toEqual([
        { name: 'QA', category: 'done', wip_limit: 5, color: null, is_default: false },
      ]),
    );
  });

  it('edits a status and moves it up with neighbour anchors', async () => {
    const captured = stubProjectSettings();
    renderAt('/projects/1/settings');
    const list = within(await screen.findByRole('list', { name: 'Statuses' }));
    fireEvent.click(list.getByRole('button', { name: 'Edit Todo' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText('Default status')).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('WIP limit (optional)'), {
      target: { value: '3' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save status' }));
    await waitFor(() =>
      expect(captured.statusPatches).toEqual([
        {
          url: '/api/v1/projects/1/statuses/10',
          body: { name: 'Todo', category: 'todo', wip_limit: 3, color: 'gray' },
        },
      ]),
    );

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const moveUp = list.getByRole('button', { name: 'Move Doing up' });
    await waitFor(() => expect(moveUp).toBeEnabled());
    fireEvent.click(moveUp);
    await waitFor(() =>
      expect(captured.statusPatches[1]).toEqual({
        url: '/api/v1/projects/1/statuses/20',
        body: { before_status_id: 10 },
      }),
    );

    const moveDown = list.getByRole('button', { name: 'Move Todo down' });
    await waitFor(() => expect(moveDown).toBeEnabled());
    fireEvent.click(moveDown);
    await waitFor(() =>
      expect(captured.statusPatches[2]).toEqual({
        url: '/api/v1/projects/1/statuses/10',
        body: { after_status_id: 20 },
      }),
    );
  });

  it('reorders with exactly two statuses in both directions', async () => {
    const captured = stubProjectSettings({
      statuses: [
        makeStatus(),
        makeStatus({
          id: 20,
          name: 'Doing',
          category: 'in_progress',
          position_key: 'b',
          is_default: false,
        }),
      ],
    });
    renderAt('/projects/1/settings');
    const list = within(await screen.findByRole('list', { name: 'Statuses' }));

    fireEvent.click(list.getByRole('button', { name: 'Move Doing up' }));
    await waitFor(() =>
      expect(captured.statusPatches[0]).toEqual({
        url: '/api/v1/projects/1/statuses/20',
        body: { before_status_id: 10 },
      }),
    );

    const moveDown = list.getByRole('button', { name: 'Move Todo down' });
    await waitFor(() => expect(moveDown).toBeEnabled());
    fireEvent.click(moveDown);
    await waitFor(() =>
      expect(captured.statusPatches[1]).toEqual({
        url: '/api/v1/projects/1/statuses/10',
        body: { after_status_id: 20 },
      }),
    );
  });

  it('shows the last-status invariant error', async () => {
    stubProjectSettings({
      statusDeleteStatus: 409,
      statusDeleteError: errorBody('last_status', 'A project must keep at least one status.'),
    });
    renderAt('/projects/1/settings');
    const list = within(await screen.findByRole('list', { name: 'Statuses' }));
    fireEvent.click(list.getByRole('button', { name: 'Delete Todo' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete status' }));
    expect(await screen.findByText('A project must keep at least one status.')).toBeInTheDocument();
  });

  it('shows the in-use conflict when deleting a status', async () => {
    stubProjectSettings({
      statusDeleteStatus: 409,
      statusDeleteError: errorBody(
        'status_in_use',
        'This status still owns tasks, including deleted ones; move them to another status first.',
      ),
    });
    renderAt('/projects/1/settings');
    const list = within(await screen.findByRole('list', { name: 'Statuses' }));
    fireEvent.click(list.getByRole('button', { name: 'Delete Todo' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete status' }));
    expect(
      await screen.findByText(
        'This status still owns tasks, including deleted ones; move them to another status first.',
      ),
    ).toBeInTheDocument();
  });

  it('creates, renames, makes default and deletes boards', async () => {
    const captured = stubProjectSettings({
      boards: [makeBoard(), makeBoard({ id: 8, name: 'Ops', is_default: false })],
    });
    renderAt('/projects/1/settings');
    fireEvent.click(await screen.findByRole('button', { name: 'New board' }));
    let dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Ops' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create board' }));
    await waitFor(() => expect(captured.boardPosts).toEqual([{ name: 'Ops', is_default: false }]));

    fireEvent.click(screen.getByRole('button', { name: 'Rename Board' }));
    dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Main' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save board' }));
    await waitFor(() =>
      expect(captured.boardPatches).toEqual([
        { url: '/api/v1/projects/1/boards/7', body: { name: 'Main' } },
      ]),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Make Ops the default' }));
    await waitFor(() =>
      expect(captured.boardPatches[1]).toEqual({
        url: '/api/v1/projects/1/boards/8',
        body: { is_default: true },
      }),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Delete Board' }));
    dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete board' }));
    await waitFor(() => expect(captured.boardDeletes).toEqual(['/api/v1/projects/1/boards/7']));
  });

  it('is read-only for a viewer', async () => {
    stubProjectSettings({ role: 'viewer', workspaceRole: 'member' });
    renderAt('/projects/1/settings');
    expect(
      await screen.findByRole('heading', { name: 'Alpha Project settings' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save project' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New status' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New board' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add member' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Delete project' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Name')).toBeDisabled();
  });

  it('surfaces a 403 from the API inline', async () => {
    stubProjectSettings({
      patchStatus: 403,
      patchError: errorBody('forbidden', 'You do not have permission to perform this action.'),
    });
    renderAt('/projects/1/settings');
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Nope' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save project' }));
    expect(
      await screen.findByText('You do not have permission to perform this action.'),
    ).toBeInTheDocument();
  });

  it('shows the shared error state when the project is invisible (404)', async () => {
    stubProjectSettings({ projectStatus: 404 });
    renderAt('/projects/1/settings');
    expect(await screen.findByText('Unable to load this project')).toBeInTheDocument();
  });

  it('discards project detail edits back to the loaded values', async () => {
    stubProjectSettings();
    renderAt('/projects/1/settings');
    const name = await screen.findByLabelText('Name');
    fireEvent.change(name, { target: { value: 'Changed' } });
    expect(screen.getByRole('button', { name: 'Save project' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));
    expect(screen.getByLabelText('Name')).toHaveValue('Alpha Project');
    expect(screen.getByRole('button', { name: 'Save project' })).toBeDisabled();
  });

  it('keeps Discard usable when the name is empty and explains a blocked save', async () => {
    stubProjectSettings();
    renderAt('/projects/1/settings');
    const name = await screen.findByLabelText('Name');
    fireEvent.change(name, { target: { value: '' } });

    const discard = screen.getByRole('button', { name: 'Discard changes' });
    expect(discard).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Save project' }));
    expect(await screen.findByText('Name is required.')).toBeInTheDocument();

    fireEvent.click(discard);
    expect(screen.getByLabelText('Name')).toHaveValue('Alpha Project');
  });

  it('has no serious axe violations', async () => {
    stubProjectSettings();
    renderAt('/projects/1/settings');
    await screen.findByRole('heading', { name: 'Alpha Project settings' });
    await expectNoSeriousAxeViolations(document.body);
  });
});

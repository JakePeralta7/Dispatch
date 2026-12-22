import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import { errorBody, installFetchStub, makeUser, parseBody, setCsrfCookie } from '../test/fetchStub';

function makeWorkspace(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    name: 'Acme',
    slug: 'acme',
    description: null,
    role: 'owner',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

function makeMember(overrides: Record<string, unknown> = {}) {
  return {
    user_id: 9,
    username: 'alice',
    display_name: 'Alice Lee',
    role: 'owner',
    created_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

interface StubOptions {
  role?: string;
  members?: Record<string, unknown>[];
  workspaceStatus?: number;
  patchStatus?: number;
  patchError?: ReturnType<typeof errorBody>;
}

function stubWorkspaceSettings(options: StubOptions = {}) {
  const captured: {
    workspacePatches: Record<string, unknown>[];
    memberPosts: Record<string, unknown>[];
    memberPatches: { url: string; body: Record<string, unknown> }[];
    memberDeletes: string[];
  } = { workspacePatches: [], memberPosts: [], memberPatches: [], memberDeletes: [] };

  installFetchStub({
    '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': () => ({ body: makeUser() }),
    '/workspaces/1/members': (init, url) => {
      const method = init.method ?? 'GET';
      if (method === 'POST') {
        const body = parseBody(init);
        captured.memberPosts.push(body);
        return {
          status: 201,
          body: makeMember({ user_id: 12, username: 'bob', display_name: 'Bob', role: body.role }),
        };
      }
      if (method === 'PATCH') {
        captured.memberPatches.push({ url, body: parseBody(init) });
        return { body: makeMember({ role: parseBody(init).role }) };
      }
      if (method === 'DELETE') {
        captured.memberDeletes.push(url);
        return { status: 204 };
      }
      return { body: { items: options.members ?? [makeMember()] } };
    },
    '/workspaces/1': (init) => {
      if ((init.method ?? 'GET') === 'PATCH') {
        const body = parseBody(init);
        captured.workspacePatches.push(body);
        if (options.patchStatus !== undefined) {
          return {
            status: options.patchStatus,
            body: options.patchError ?? errorBody('forbidden', 'Forbidden.'),
          };
        }
        return { body: makeWorkspace(body) };
      }
      if (options.workspaceStatus !== undefined) {
        return {
          status: options.workspaceStatus,
          body: errorBody('not_found', 'Workspace not found.'),
        };
      }
      return { body: makeWorkspace({ role: options.role ?? 'owner' }) };
    },
    '/workspaces': () => ({ body: { items: [makeWorkspace({ role: options.role ?? 'owner' })] } }),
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

describe('WorkspaceSettingsPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('renders the workspace, its members and the management controls for an owner', async () => {
    stubWorkspaceSettings();
    renderAt('/workspaces/1/settings');

    expect(await screen.findByRole('heading', { name: 'Acme settings' })).toBeInTheDocument();
    const table = await screen.findByRole('table', { name: 'Members' });
    expect(within(table).getByText('Alice Lee')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add member' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save workspace' })).toBeDisabled();
  });

  it('renames the workspace through PATCH /workspaces/1', async () => {
    const captured = stubWorkspaceSettings();
    renderAt('/workspaces/1/settings');
    const name = await screen.findByLabelText('Name');
    fireEvent.change(name, { target: { value: 'Acme Renamed' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save workspace' }));

    await waitFor(() =>
      expect(captured.workspacePatches).toEqual([{ name: 'Acme Renamed', description: null }]),
    );
  });

  it('adds a member with a role', async () => {
    const captured = stubWorkspaceSettings();
    renderAt('/workspaces/1/settings');
    await screen.findByRole('table', { name: 'Members' });
    fireEvent.click(screen.getByRole('button', { name: 'Add member' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('User ID'), { target: { value: '12' } });
    fireEvent.change(within(dialog).getByLabelText('Role'), { target: { value: 'admin' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add member' }));

    await waitFor(() => expect(captured.memberPosts).toEqual([{ user_id: 12, role: 'admin' }]));
  });

  it('changes a member role and removes a member', async () => {
    const captured = stubWorkspaceSettings({
      members: [
        makeMember({ user_id: 9, display_name: 'Alice Lee', role: 'member' }),
        makeMember({ user_id: 10, username: 'mina', display_name: 'Mina Park', role: 'viewer' }),
      ],
    });
    renderAt('/workspaces/1/settings');
    const table = await screen.findByRole('table', { name: 'Members' });
    const roleSelect = within(table).getByLabelText('Role for Alice Lee');
    fireEvent.change(roleSelect, { target: { value: 'admin' } });
    await waitFor(() =>
      expect(captured.memberPatches).toEqual([
        { url: '/api/v1/workspaces/1/members/9', body: { role: 'admin' } },
      ]),
    );

    fireEvent.click(within(table).getByRole('button', { name: 'Remove Mina Park' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove member' }));
    await waitFor(() =>
      expect(captured.memberDeletes).toEqual(['/api/v1/workspaces/1/members/10']),
    );
  });

  it('is read-only for a plain member', async () => {
    stubWorkspaceSettings({ role: 'member' });
    renderAt('/workspaces/1/settings');
    expect(await screen.findByRole('heading', { name: 'Acme settings' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add member' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save workspace' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Role for Alice Lee')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Remove Alice Lee' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Name')).toBeDisabled();
  });

  it('surfaces a 403 from the API inline', async () => {
    stubWorkspaceSettings({
      patchStatus: 403,
      patchError: errorBody('forbidden', 'You do not have permission to perform this action.'),
    });
    renderAt('/workspaces/1/settings');
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Nope' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save workspace' }));
    expect(
      await screen.findByText('You do not have permission to perform this action.'),
    ).toBeInTheDocument();
  });

  it('shows the shared error state when the workspace is invisible (404)', async () => {
    stubWorkspaceSettings({ workspaceStatus: 404 });
    renderAt('/workspaces/1/settings');
    expect(await screen.findByText('Unable to load this workspace')).toBeInTheDocument();
  });

  it('discards workspace detail edits back to the loaded values', async () => {
    stubWorkspaceSettings();
    renderAt('/workspaces/1/settings');
    const name = await screen.findByLabelText('Name');
    fireEvent.change(name, { target: { value: 'Changed' } });
    expect(screen.getByRole('button', { name: 'Save workspace' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));
    expect(screen.getByLabelText('Name')).toHaveValue('Acme');
    expect(screen.getByRole('button', { name: 'Save workspace' })).toBeDisabled();
  });

  it('keeps Discard usable when the name is empty and explains a blocked save', async () => {
    stubWorkspaceSettings();
    renderAt('/workspaces/1/settings');
    const name = await screen.findByLabelText('Name');
    fireEvent.change(name, { target: { value: '' } });

    const discard = screen.getByRole('button', { name: 'Discard changes' });
    expect(discard).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Save workspace' }));
    expect(await screen.findByText('Name is required.')).toBeInTheDocument();

    fireEvent.click(discard);
    expect(screen.getByLabelText('Name')).toHaveValue('Acme');
  });

  it('confirms before leaving with unsaved workspace edits', async () => {
    stubWorkspaceSettings();
    const { router } = renderAt('/workspaces/1/settings');
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Changed' } });

    const breadcrumbs = screen.getByRole('navigation', { name: 'Breadcrumb' });
    fireEvent.click(within(breadcrumbs).getByRole('link', { name: 'My Projects' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Unsaved settings changes')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Discard and leave' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/'));
  });

  it('has no serious axe violations', async () => {
    stubWorkspaceSettings();
    renderAt('/workspaces/1/settings');
    await screen.findByRole('heading', { name: 'Acme settings' });
    await expectNoSeriousAxeViolations(document.body);
  });
});

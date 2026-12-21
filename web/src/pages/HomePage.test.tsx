import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import { errorBody, installFetchStub, makeUser, parseBody, setCsrfCookie } from '../test/fetchStub';

class FakeWebSocket {
  readyState = 0;
  onopen: ((event: unknown) => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code?: number }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;
  send(): void {}
  close(): void {
    this.readyState = 3;
  }
}

function makeWorkspace(overrides: Record<string, unknown> = {}): Record<string, unknown> {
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

function makeProjectListItem(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: 1,
    workspace_id: 1,
    name: 'Alpha Project',
    slug: 'alpha',
    key_prefix: 'ALP',
    description: null,
    is_archived: false,
    dependency_enforcement: 'warn',
    role: 'member',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

interface StubOptions {
  projects: Record<string, unknown>[];
  workspaces: Record<string, unknown>[];
  projectStatus?: number;
  projectError?: ReturnType<typeof errorBody>;
  workspacesStatus?: number;
}

function stubHome(options: StubOptions) {
  const captured: {
    workspacePosts: Record<string, unknown>[];
    projectPosts: { workspaceId: number; body: Record<string, unknown> }[];
  } = { workspacePosts: [], projectPosts: [] };
  const createdProject = () => {
    const last = captured.projectPosts[captured.projectPosts.length - 1];
    return {
      id: 42,
      workspace_id: last ? last.workspaceId : 1,
      name: String(last?.body.name ?? 'Gamma Project'),
      slug: String(last?.body.slug ?? 'gamma-project'),
      key_prefix: String(last?.body.key_prefix ?? 'GAMMA'),
      description: null,
      is_archived: false,
      dependency_enforcement: 'warn',
      role: 'owner',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    };
  };
  installFetchStub({
    '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': () => ({ body: makeUser() }),
    '/ws/tickets': () => ({ body: { ticket: 'ws-ticket', expires_in: 60 } }),
    '/workspaces': (init, url) => {
      const method = init.method ?? 'GET';
      if (method === 'POST' && url.includes('/projects')) {
        const body = parseBody(init);
        const match = /\/workspaces\/(\d+)\/projects/.exec(url);
        captured.projectPosts.push({ workspaceId: match ? Number(match[1]) : -1, body });
        if ((options.projectStatus ?? 201) >= 400 && options.projectError) {
          return { status: options.projectStatus, body: options.projectError };
        }
        return { status: 201, body: createdProject() };
      }
      if (options.workspacesStatus !== undefined) {
        return {
          status: options.workspacesStatus,
          body: errorBody('server_error', 'The workspace list is unavailable.'),
        };
      }
      if (method === 'POST') {
        const body = parseBody(init);
        captured.workspacePosts.push(body);
        return {
          status: 201,
          body: makeWorkspace({ id: 5, name: String(body.name ?? 'New'), slug: 'new-ws' }),
        };
      }
      return { body: { items: options.workspaces } };
    },
    '/projects/42/boards': () => ({
      body: {
        items: [
          {
            id: 7,
            project_id: 42,
            name: 'Board',
            is_default: true,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      },
    }),
    '/projects/42/members': () => ({ body: { items: [] } }),
    '/projects/42/tasks': () => ({ body: { items: [] } }),
    '/projects/42/columns': () => ({
      body: {
        board_id: 7,
        project_id: 42,
        columns: [
          {
            status: {
              id: 10,
              name: 'Todo',
              color: null,
              position_key: 'a',
              category: 'todo',
              wip_limit: null,
              is_default: true,
            },
            wip_limit: null,
            task_count: 0,
            tasks: [],
          },
        ],
      },
    }),
    '/projects/42': () => ({ body: createdProject() }),
    '/projects': () => ({ body: { items: options.projects } }),
  });
  vi.stubGlobal('WebSocket', FakeWebSocket);
  return captured;
}

function renderHome() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('HomePage new project creation', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('creates a project in an existing workspace and navigates to its board', async () => {
    const captured = stubHome({
      projects: [makeProjectListItem()],
      workspaces: [makeWorkspace()],
    });
    renderHome();
    expect(await screen.findByRole('link', { name: /Alpha Project/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    const nameInput = await screen.findByLabelText('Project name');
    fireEvent.change(nameInput, { target: { value: 'Gamma Project' } });
    expect(screen.getByLabelText('Project slug')).toHaveValue('gamma-project');
    expect(screen.getByLabelText('Key prefix')).toHaveValue('GAMMA');

    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));

    expect(await screen.findByRole('heading', { name: 'Gamma Project' })).toBeInTheDocument();
    expect(captured.workspacePosts).toEqual([]);
    expect(captured.projectPosts).toEqual([
      {
        workspaceId: 1,
        body: { name: 'Gamma Project', key_prefix: 'GAMMA', slug: 'gamma-project' },
      },
    ]);
  });

  it('empty home CTA creates a new workspace then a project in it', async () => {
    const captured = stubHome({ projects: [], workspaces: [makeWorkspace()] });
    renderHome();
    expect(await screen.findByText('No projects yet')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    fireEvent.change(await screen.findByLabelText('Workspace'), {
      target: { value: '__new__' },
    });
    fireEvent.change(screen.getByLabelText('Workspace name'), {
      target: { value: 'New Workspace' },
    });
    fireEvent.change(screen.getByLabelText('Project name'), {
      target: { value: 'Delta Project' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));

    expect(await screen.findByRole('heading', { name: 'Delta Project' })).toBeInTheDocument();
    expect(captured.workspacePosts).toEqual([{ name: 'New Workspace' }]);
    expect(captured.projectPosts).toEqual([
      {
        workspaceId: 5,
        body: { name: 'Delta Project', key_prefix: 'DELTA', slug: 'delta-project' },
      },
    ]);
  });

  it('links each workspace to its settings page', async () => {
    stubHome({ projects: [makeProjectListItem()], workspaces: [makeWorkspace()] });
    renderHome();
    expect(await screen.findByRole('link', { name: /Acme/ })).toHaveAttribute(
      'href',
      '/workspaces/1/settings',
    );
  });

  it('surfaces a workspace load failure with a retry', async () => {
    stubHome({ projects: [makeProjectListItem()], workspaces: [], workspacesStatus: 500 });
    renderHome();
    expect(
      await screen.findByText('Unable to load workspaces.', {}, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('surfaces a duplicate-slug 409 inline and keeps the dialog open', async () => {
    const captured = stubHome({
      projects: [makeProjectListItem()],
      workspaces: [makeWorkspace()],
      projectStatus: 409,
      projectError: errorBody(
        'slug_taken',
        'That project slug is already in use in this workspace.',
      ),
    });
    renderHome();
    expect(await screen.findByRole('link', { name: /Alpha Project/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    fireEvent.change(await screen.findByLabelText('Project name'), {
      target: { value: 'Gamma Project' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));

    expect(
      await screen.findByText('That project slug is already in use in this workspace.'),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Project name')).toHaveValue('Gamma Project');
    await waitFor(() => expect(captured.projectPosts).toHaveLength(1));
  });
});

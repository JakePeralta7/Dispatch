import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient, myProjectsQueryKey } from '../api/hooks';
import { formatDateTime } from '../features/shared/dates';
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
  projectsStatus?: number;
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
    '/projects': () => {
      if (options.projectsStatus !== undefined) {
        return {
          status: options.projectsStatus,
          body: errorBody('server_error', 'The project list is unavailable.'),
        };
      }
      return { body: { items: options.projects } };
    },
  });
  vi.stubGlobal('WebSocket', FakeWebSocket);
  return captured;
}

function renderHome(client = createQueryClient()) {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={client}>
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

    const acme = await screen.findByRole('region', { name: 'Acme' });
    expect(within(acme).queryByText('No projects')).not.toBeInTheDocument();
    expect(within(acme).queryByText('No projects in this workspace yet.')).not.toBeInTheDocument();
    expect(within(acme).queryByText('0 projects')).not.toBeInTheDocument();
    expect(within(acme).getByRole('link', { name: 'Acme' })).toHaveAttribute(
      'href',
      '/workspaces/1/settings',
    );
    expect(within(acme).getByRole('link', { name: 'Templates for Acme' })).toHaveAttribute(
      'href',
      '/workspaces/1/templates',
    );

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
    expect(await screen.findByRole('link', { name: 'Acme' })).toHaveAttribute(
      'href',
      '/workspaces/1/settings',
    );
  });

  it('groups projects under the workspace that owns them in API order', async () => {
    stubHome({
      workspaces: [
        makeWorkspace({ id: 1, name: 'Acme' }),
        makeWorkspace({ id: 2, name: 'Beta', slug: 'beta', role: 'member' }),
      ],
      projects: [
        makeProjectListItem({ id: 20, workspace_id: 2, name: 'Beta One', key_prefix: 'B1' }),
        makeProjectListItem({ id: 11, workspace_id: 1, name: 'Alpha One', key_prefix: 'A1' }),
        makeProjectListItem({ id: 12, workspace_id: 1, name: 'Alpha Two', key_prefix: 'A2' }),
      ],
    });
    renderHome();

    const acme = await screen.findByRole('region', { name: 'Acme' });
    const beta = screen.getByRole('region', { name: 'Beta' });
    const projectHrefs = (region: HTMLElement) =>
      within(region)
        .getAllByRole('link')
        .map((link) => link.getAttribute('href'))
        .filter((href): href is string => href?.startsWith('/projects/') ?? false);

    expect(projectHrefs(acme)).toEqual(['/projects/11', '/projects/12']);
    expect(projectHrefs(beta)).toEqual(['/projects/20']);
    expect(within(acme).getByRole('link', { name: /Alpha One/ })).toHaveAttribute(
      'href',
      '/projects/11',
    );
    expect(within(beta).getByRole('link', { name: /Beta One/ })).toHaveAttribute(
      'href',
      '/projects/20',
    );
    expect(within(acme).queryByRole('link', { name: /Beta One/ })).not.toBeInTheDocument();
  });

  it('scopes workspace settings and Templates links to each workspace section', async () => {
    stubHome({
      workspaces: [
        makeWorkspace({ id: 1, name: 'Acme' }),
        makeWorkspace({ id: 2, name: 'Beta', slug: 'beta', role: 'admin' }),
      ],
      projects: [
        makeProjectListItem({ id: 11, workspace_id: 1, name: 'Alpha Project' }),
        makeProjectListItem({ id: 20, workspace_id: 2, name: 'Beta Project', key_prefix: 'BET' }),
      ],
    });
    renderHome();

    const acme = await screen.findByRole('region', { name: 'Acme' });
    const beta = screen.getByRole('region', { name: 'Beta' });

    expect(within(acme).getByRole('link', { name: 'Acme' })).toHaveAttribute(
      'href',
      '/workspaces/1/settings',
    );
    const acmeTemplates = within(acme).getByRole('link', { name: 'Templates for Acme' });
    expect(acmeTemplates).toHaveTextContent('Templates');
    expect(acmeTemplates).toHaveAttribute('href', '/workspaces/1/templates');
    expect(acmeTemplates).toHaveAttribute('title', 'Templates for Acme');

    expect(within(beta).getByRole('link', { name: 'Beta' })).toHaveAttribute(
      'href',
      '/workspaces/2/settings',
    );
    const betaTemplates = within(beta).getByRole('link', { name: 'Templates for Beta' });
    expect(betaTemplates).toHaveTextContent('Templates');
    expect(betaTemplates).toHaveAttribute('href', '/workspaces/2/templates');
    expect(betaTemplates).toHaveAttribute('title', 'Templates for Beta');
  });

  it('still shows a workspace that has no projects', async () => {
    stubHome({
      workspaces: [
        makeWorkspace({ id: 1, name: 'Acme', description: '  Operations workspace  ' }),
        makeWorkspace({ id: 2, name: 'Beta', slug: 'beta', role: 'member' }),
        makeWorkspace({ id: 3, name: 'Gamma', slug: 'gamma', description: '   ' }),
      ],
      projects: [
        makeProjectListItem({ id: 20, workspace_id: 2, name: 'Beta Project', key_prefix: 'BET' }),
      ],
    });
    renderHome();

    const acme = await screen.findByRole('region', { name: 'Acme' });
    const acmeDescription = within(acme).getByText('Operations workspace');
    expect(acmeDescription).toHaveClass('line-clamp-1', 'wrap-anywhere');
    expect(acmeDescription).toHaveAttribute('title', 'Operations workspace');
    expect(acmeDescription.textContent).toBe('Operations workspace');
    expect(within(acme).getByText('No projects')).toBeInTheDocument();
    expect(within(acme).queryByText('No projects in this workspace yet.')).not.toBeInTheDocument();
    expect(acme.querySelector('ul')).toBeNull();
    expect(within(acme).getByRole('link', { name: 'Acme' })).toHaveAttribute(
      'href',
      '/workspaces/1/settings',
    );
    expect(within(acme).getByRole('link', { name: 'Templates for Acme' })).toHaveAttribute(
      'href',
      '/workspaces/1/templates',
    );
    expect(within(acme).queryByRole('link', { name: /Beta Project/ })).not.toBeInTheDocument();

    const beta = screen.getByRole('region', { name: 'Beta' });
    expect(within(beta).getByText('1 project')).toBeInTheDocument();
    expect(within(beta).getByRole('link', { name: /Beta Project/ })).toHaveAttribute(
      'href',
      '/projects/20',
    );

    const gamma = screen.getByRole('region', { name: 'Gamma' });
    expect(within(gamma).getByText('No projects')).toBeInTheDocument();
    expect(gamma.querySelector('p')).toBeNull();
  });

  it('renders a fallback section for projects whose workspace is missing', async () => {
    stubHome({
      workspaces: [makeWorkspace({ id: 1, name: 'Acme' })],
      projects: [
        makeProjectListItem({ id: 11, workspace_id: 1, name: 'Alpha Project' }),
        makeProjectListItem({
          id: 90,
          workspace_id: 99,
          name: 'Orphan Project',
          key_prefix: 'ORP',
        }),
      ],
    });
    renderHome();

    const fallback = await screen.findByRole('region', { name: 'Workspace #99' });
    expect(
      within(fallback).getByText(
        'Workspace details are unavailable, but these projects are still accessible.',
      ),
    ).toBeInTheDocument();
    expect(within(fallback).getByRole('link', { name: /Orphan Project/ })).toHaveAttribute(
      'href',
      '/projects/90',
    );
    expect(within(fallback).queryByRole('link', { name: /Templates/ })).toBeNull();

    const acme = screen.getByRole('region', { name: 'Acme' });
    expect(within(acme).getByRole('link', { name: /Alpha Project/ })).toHaveAttribute(
      'href',
      '/projects/11',
    );
  });

  it('enriches project rows with key, description, role, updated time and archive status', async () => {
    const updatedAt = '2020-03-05T12:00:00Z';
    stubHome({
      workspaces: [makeWorkspace()],
      projects: [
        makeProjectListItem({
          id: 7,
          name: 'Incident Response',
          key_prefix: 'IR',
          description: 'Coordinates on-call incidents and postmortems.',
          role: 'member',
          is_archived: true,
          updated_at: updatedAt,
        }),
      ],
    });
    renderHome();

    const row = await screen.findByRole('link', { name: /Incident Response/ });
    expect(row).toHaveAttribute('href', '/projects/7');
    expect(within(row).getByText('Incident Response')).toBeInTheDocument();
    expect(within(row).getByText('IR')).toBeInTheDocument();
    expect(within(row).getByText('Archived')).toBeInTheDocument();
    const description = within(row).getByText('Coordinates on-call incidents and postmortems.');
    expect(description).toHaveClass('line-clamp-2', 'wrap-anywhere');
    expect(description).toHaveAttribute('title', 'Coordinates on-call incidents and postmortems.');
    expect(within(row).getByText('Member')).toBeInTheDocument();
    expect(screen.queryByText('Owner')).not.toBeInTheDocument();
    expect(screen.queryByText('Admin')).not.toBeInTheDocument();
    const updated = row.querySelector('time');
    expect(updated).not.toBeNull();
    expect(updated).toHaveAttribute('dateTime', updatedAt);
    expect(updated).toHaveAttribute('title', formatDateTime(updatedAt));
    expect(updated).toHaveTextContent('Updated Mar 5, 2020');
  });

  it('shows workspace roles only when they differ from the default owner role', async () => {
    stubHome({
      workspaces: [
        makeWorkspace({ id: 1, name: 'Acme', role: 'owner' }),
        makeWorkspace({ id: 2, name: 'Beta', slug: 'beta', role: 'admin' }),
      ],
      projects: [
        makeProjectListItem({ id: 11, workspace_id: 1, name: 'Alpha Project', role: 'admin' }),
        makeProjectListItem({
          id: 12,
          workspace_id: 1,
          name: 'Alpha Owner Project',
          key_prefix: 'AOP',
          role: 'owner',
        }),
        makeProjectListItem({
          id: 20,
          workspace_id: 2,
          name: 'Beta Project',
          key_prefix: 'BET',
          role: 'admin',
        }),
      ],
    });
    renderHome();

    const acme = await screen.findByRole('region', { name: 'Acme' });
    expect(within(acme).queryByText('Owner')).not.toBeInTheDocument();
    expect(within(acme).queryByText('Admin')).not.toBeInTheDocument();
    const beta = screen.getByRole('region', { name: 'Beta' });
    expect(within(beta).getAllByText('Admin')).toHaveLength(1);
  });

  it('shows project roles only when they differ from the owning workspace effective role', async () => {
    stubHome({
      workspaces: [
        makeWorkspace({ id: 1, name: 'Acme', role: 'owner' }),
        makeWorkspace({ id: 2, name: 'Beta', slug: 'beta', role: 'member' }),
      ],
      projects: [
        makeProjectListItem({
          id: 11,
          workspace_id: 1,
          name: 'Owner Admin Project',
          key_prefix: 'OAP',
          role: 'admin',
        }),
        makeProjectListItem({
          id: 12,
          workspace_id: 1,
          name: 'Owner Owner Project',
          key_prefix: 'OOP',
          role: 'owner',
        }),
        makeProjectListItem({
          id: 13,
          workspace_id: 1,
          name: 'Owner Member Project',
          key_prefix: 'OMP',
          role: 'member',
        }),
        makeProjectListItem({
          id: 20,
          workspace_id: 2,
          name: 'Member Same Project',
          key_prefix: 'MSP',
          role: 'member',
        }),
        makeProjectListItem({
          id: 21,
          workspace_id: 2,
          name: 'Member Admin Project',
          key_prefix: 'MAP',
          role: 'admin',
        }),
        makeProjectListItem({
          id: 90,
          workspace_id: 99,
          name: 'Orphan Admin Project',
          key_prefix: 'OAP2',
          role: 'admin',
        }),
        makeProjectListItem({
          id: 91,
          workspace_id: 99,
          name: 'Orphan Owner Project',
          key_prefix: 'OOP2',
          role: 'owner',
        }),
        makeProjectListItem({
          id: 92,
          workspace_id: 99,
          name: 'Orphan Member Project',
          key_prefix: 'OMP2',
          role: 'member',
        }),
      ],
    });
    renderHome();

    const acme = await screen.findByRole('region', { name: 'Acme' });
    const ownerAdmin = within(acme).getByRole('link', { name: /Owner Admin Project/ });
    expect(within(ownerAdmin).queryByText('Admin')).not.toBeInTheDocument();
    const ownerOwner = within(acme).getByRole('link', { name: /Owner Owner Project/ });
    expect(within(ownerOwner).queryByText('Owner')).not.toBeInTheDocument();
    const ownerMember = within(acme).getByRole('link', { name: /Owner Member Project/ });
    expect(within(ownerMember).getByText('Member')).toBeInTheDocument();

    const beta = screen.getByRole('region', { name: 'Beta' });
    const memberSame = within(beta).getByRole('link', { name: /Member Same Project/ });
    expect(within(memberSame).queryByText('Member')).not.toBeInTheDocument();
    const memberAdmin = within(beta).getByRole('link', { name: /Member Admin Project/ });
    expect(within(memberAdmin).getByText('Admin')).toBeInTheDocument();

    const fallback = screen.getByRole('region', { name: 'Workspace #99' });
    const orphanAdmin = within(fallback).getByRole('link', { name: /Orphan Admin Project/ });
    expect(within(orphanAdmin).queryByText('Admin')).not.toBeInTheDocument();
    const orphanOwner = within(fallback).getByRole('link', { name: /Orphan Owner Project/ });
    expect(within(orphanOwner).queryByText('Owner')).not.toBeInTheDocument();
    const orphanMember = within(fallback).getByRole('link', { name: /Orphan Member Project/ });
    expect(within(orphanMember).getByText('Member')).toBeInTheDocument();
  });

  it('shows the Guest workspace role and hides project roles within the guest cap', async () => {
    stubHome({
      workspaces: [makeWorkspace({ id: 1, name: 'Guest Space', role: 'guest' })],
      projects: [
        makeProjectListItem({
          id: 11,
          workspace_id: 1,
          name: 'Commenter Project',
          key_prefix: 'COM',
          role: 'commenter',
        }),
        makeProjectListItem({
          id: 12,
          workspace_id: 1,
          name: 'Viewer Project',
          key_prefix: 'VIE',
          role: 'viewer',
        }),
      ],
    });
    renderHome();

    const region = await screen.findByRole('region', { name: 'Guest Space' });
    expect(within(region).getByText('Guest')).toBeInTheDocument();
    const commenterRow = within(region).getByRole('link', { name: /Commenter Project/ });
    expect(within(commenterRow).queryByText('Commenter')).not.toBeInTheDocument();
    const viewerRow = within(region).getByRole('link', { name: /Viewer Project/ });
    expect(within(viewerRow).getByText('Viewer')).toBeInTheDocument();
  });

  it('surfaces a project load failure with a retry', async () => {
    stubHome({ projects: [], workspaces: [makeWorkspace()], projectsStatus: 500 });
    renderHome();
    expect(
      await screen.findByText('Unable to load projects', {}, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
    const acme = await screen.findByRole('region', { name: 'Acme' });
    expect(within(acme).getByText('Projects could not be loaded.')).toBeInTheDocument();
    expect(within(acme).queryByText('No projects')).not.toBeInTheDocument();
    expect(within(acme).queryByText('0 projects')).not.toBeInTheDocument();
    expect(within(acme).getByRole('link', { name: 'Acme' })).toHaveAttribute(
      'href',
      '/workspaces/1/settings',
    );
    expect(within(acme).getByRole('link', { name: 'Templates for Acme' })).toHaveAttribute(
      'href',
      '/workspaces/1/templates',
    );
  });

  it('hides stale cached projects when a projects refetch fails', async () => {
    const client = createQueryClient();
    client.setQueryData(myProjectsQueryKey, { items: [makeProjectListItem()] });
    stubHome({ projects: [], workspaces: [makeWorkspace()], projectsStatus: 500 });
    renderHome(client);
    expect(await screen.findByRole('link', { name: /Alpha Project/ })).toBeInTheDocument();

    void client.invalidateQueries({ queryKey: myProjectsQueryKey });
    expect(
      await screen.findByText('Unable to load projects', {}, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Alpha Project/ })).not.toBeInTheDocument();

    const acme = await screen.findByRole('region', { name: 'Acme' });
    expect(within(acme).getByText('Projects could not be loaded.')).toBeInTheDocument();
    expect(within(acme).queryByText('1 project')).not.toBeInTheDocument();
    expect(within(acme).getByRole('link', { name: 'Acme' })).toHaveAttribute(
      'href',
      '/workspaces/1/settings',
    );
    expect(within(acme).getByRole('link', { name: 'Templates for Acme' })).toHaveAttribute(
      'href',
      '/workspaces/1/templates',
    );
  });

  it('surfaces a workspace load failure with a retry while keeping projects visible', async () => {
    stubHome({ projects: [makeProjectListItem()], workspaces: [], workspacesStatus: 500 });
    renderHome();
    expect(
      await screen.findByText('Unable to load workspaces.', {}, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    const fallback = await screen.findByRole('region', { name: 'Workspace #1' });
    expect(within(fallback).getByRole('link', { name: /Alpha Project/ })).toHaveAttribute(
      'href',
      '/projects/1',
    );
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

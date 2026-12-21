import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import {
  authRoutes,
  installFetchStub,
  makeUser,
  parseBody,
  setCsrfCookie,
} from '../test/fetchStub';

const ISO = '2026-01-01T00:00:00Z';
const filters = {
  project_ids: [],
  status_ids: [],
  assignee_ids: [],
  priority: [],
  date_from: null,
  date_to: null,
  include_subtasks: false,
  timezone: 'UTC',
};
const workspace = {
  id: 1,
  name: 'Acme',
  slug: 'acme',
  description: null,
  role: 'owner',
  created_at: ISO,
  updated_at: ISO,
};
const project = {
  id: 1,
  workspace_id: 1,
  name: 'Ops',
  slug: 'ops',
  key_prefix: 'OPS',
  description: null,
  is_archived: false,
  dependency_enforcement: 'warn',
  role: 'owner',
  created_at: ISO,
  updated_at: ISO,
};
function dashboard(overrides: Record<string, unknown> = {}) {
  return {
    id: 5,
    workspace_id: 1,
    project_id: null,
    name: 'Sprint report',
    description: 'Weekly view',
    sharing: 'private',
    filters,
    owner_id: 1,
    owner_display_name: 'Alice Admin',
    is_default: false,
    can_write: true,
    version: 1,
    widget_count: 0,
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

function stubIndex() {
  const captured = { creates: [] as Record<string, unknown>[] };
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/ws/tickets': () => ({ body: { ticket: 'ws-ticket', expires_in: 60 } }),
    '/dashboards/6/data': () => ({
      body: {
        dashboard_id: 6,
        name: 'New report',
        workspace_id: 1,
        project_ids: [1],
        filters,
        widgets: [],
        generated_at: ISO,
      },
    }),
    '/dashboards/6': () => ({
      body: {
        ...dashboard({ id: 6, name: 'New report' }),
        widgets: [],
      },
    }),
    '/workspaces/1/dashboards': (init) => {
      if ((init.method ?? 'GET') === 'POST') {
        const body = parseBody(init);
        captured.creates.push(body);
        return {
          status: 201,
          body: { ...dashboard({ id: 6, name: String(body.name) }), widgets: [] },
        };
      }
      return { body: { items: [dashboard()] } };
    },
    '/workspaces': () => ({ body: { items: [workspace] } }),
    '/projects': () => ({ body: { items: [project] } }),
    '/workspaces/1/members': () => ({ body: { items: [] } }),
  });
  return captured;
}

function renderPage() {
  render(
    <MemoryRouter initialEntries={['/dashboards']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('DashboardsPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('lists readable dashboards with sharing and owner', async () => {
    stubIndex();
    renderPage();
    expect(await screen.findByRole('heading', { name: 'Dashboards' })).toBeInTheDocument();
    const link = await screen.findByRole('link', { name: /Sprint report/ });
    expect(link).toHaveAttribute('href', '/dashboards/5');
    expect(screen.getByText(/0 widget/)).toBeInTheDocument();
    expect(screen.getByText(/owned by Alice Admin/)).toBeInTheDocument();
  });

  it('creates a dashboard and opens it', async () => {
    const captured = stubIndex();
    renderPage();
    await screen.findByRole('link', { name: /Sprint report/ });
    fireEvent.click(screen.getByRole('button', { name: /New dashboard/ }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), {
      target: { value: 'New report' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create dashboard' }));
    await waitFor(() => expect(captured.creates).toHaveLength(1));
    expect(captured.creates[0]).toMatchObject({ name: 'New report', sharing: 'private' });
    expect(await screen.findByRole('heading', { name: 'New report' })).toBeInTheDocument();
  });
});

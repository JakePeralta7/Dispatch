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

const widget = {
  id: 7,
  dashboard_id: 5,
  kind: 'count',
  title: 'Tasks by status',
  config: { group_by: 'status' },
  position_key: 'a',
  version: 1,
  created_at: ISO,
  updated_at: ISO,
};

function dashboard(overrides: Record<string, unknown> = {}) {
  return {
    id: 5,
    workspace_id: 1,
    project_id: null,
    name: 'Sprint report',
    description: null,
    sharing: 'private',
    filters,
    owner_id: 1,
    owner_display_name: 'Alice Admin',
    is_default: false,
    can_write: true,
    version: 1,
    widget_count: 1,
    widgets: [widget],
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

const widgetData = {
  widget_id: 7,
  kind: 'count',
  title: 'Tasks by status',
  total: 3,
  buckets: [
    { key: '1', label: 'Todo', count: 2 },
    { key: '2', label: 'Done', count: 1 },
  ],
  completion: [],
  overdue: null,
  workload: [],
};

function reportData() {
  return {
    dashboard_id: 5,
    name: 'Sprint report',
    workspace_id: 1,
    project_ids: [1],
    filters,
    widgets: [widgetData],
    generated_at: ISO,
  };
}

function stubDashboard(options: { canWrite?: boolean } = {}) {
  const canWrite = options.canWrite ?? true;
  const captured = {
    dataCalls: 0,
    widgetPosts: [] as Record<string, unknown>[],
    widgetDeletes: 0,
    dashboardPatches: [] as Record<string, unknown>[],
    dashboardDeletes: 0,
    defaultPuts: 0,
  };
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/ws/tickets': () => ({ body: { ticket: 'ws-ticket', expires_in: 60 } }),
    '/dashboards/5/data': () => {
      captured.dataCalls += 1;
      return { body: reportData() };
    },
    '/dashboards/5/widgets/7': (init) => {
      if ((init.method ?? 'GET') === 'DELETE') {
        captured.widgetDeletes += 1;
        return { status: 204 };
      }
      return { body: widget };
    },
    '/dashboards/5/widgets': (init) => {
      captured.widgetPosts.push(parseBody(init));
      return {
        status: 201,
        body: { ...widget, id: 8, title: 'By priority', config: { group_by: 'priority' } },
      };
    },
    '/dashboards/5/default': () => {
      captured.defaultPuts += 1;
      return { body: dashboard({ is_default: true }) };
    },
    '/dashboards/5': (init) => {
      const method = init.method ?? 'GET';
      if (method === 'PATCH') {
        captured.dashboardPatches.push(parseBody(init));
        return { body: dashboard({ name: 'Renamed', version: 2 }) };
      }
      if (method === 'DELETE') {
        captured.dashboardDeletes += 1;
        return { status: 204 };
      }
      return { body: dashboard({ can_write: canWrite }) };
    },
    '/workspaces/1/dashboards': () => ({ body: { items: [dashboard()] } }),
    '/workspaces/1/members': () => ({ body: { items: [] } }),
    '/workspaces/1/custom-fields': () => ({ body: { items: [] } }),
    '/workspaces/1/goals': () => ({
      body: {
        items: [
          {
            id: 5,
            workspace_id: 1,
            title: 'Retention',
            description: null,
            kind: 'objective',
            parent_goal_id: null,
            owner_id: 1,
            owner_display_name: 'Alice Admin',
            status: 'on_track',
            progress_mode: 'manual',
            progress: 40,
            progress_total: 0,
            progress_completed: 0,
            linked_project_count: 0,
            linked_task_count: 0,
            can_write: true,
            version: 1,
            created_at: ISO,
            updated_at: ISO,
          },
        ],
      },
    }),
    '/workspaces/1/portfolios': () => ({
      body: {
        items: [
          {
            id: 4,
            workspace_id: 1,
            name: 'Core',
            description: null,
            owner_id: 1,
            owner_display_name: 'Alice Admin',
            health: 'on_track',
            project_count: 0,
            task_count: 0,
            completed_tasks: 0,
            open_tasks: 0,
            overdue_tasks: 0,
            completion_percent: 0,
            can_write: true,
            version: 1,
            created_at: ISO,
            updated_at: ISO,
          },
        ],
      },
    }),
    '/projects': () => ({ body: { items: [] } }),
    '/workspaces': () => ({ body: { items: [] } }),
  });
  return captured;
}

function renderPage() {
  render(
    <MemoryRouter initialEntries={['/dashboards/5']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('DashboardPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('renders the saved report, refreshes it and sets the default', async () => {
    const captured = stubDashboard();
    renderPage();
    expect(await screen.findByRole('heading', { name: 'Sprint report' })).toBeInTheDocument();
    expect(screen.getByRole('table', { name: /Tasks by status/ })).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'Todo' })).toBeInTheDocument();
    expect(await screen.findByText(/generated/i)).toBeInTheDocument();
    const before = captured.dataCalls;
    fireEvent.click(screen.getByRole('button', { name: /Refresh/ }));
    await waitFor(() => expect(captured.dataCalls).toBeGreaterThan(before));
    fireEvent.click(screen.getByRole('button', { name: /Make default/ }));
    await waitFor(() => expect(captured.defaultPuts).toBe(1));
  });

  it('adds a widget through the kind-driven dialog', async () => {
    const captured = stubDashboard();
    renderPage();
    await screen.findByRole('heading', { name: 'Sprint report' });
    fireEvent.click(screen.getByRole('button', { name: /Add widget/ }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Title'), {
      target: { value: 'By priority' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add widget' }));
    await waitFor(() => expect(captured.widgetPosts).toHaveLength(1));
    expect(captured.widgetPosts[0]).toEqual({
      kind: 'count',
      title: 'By priority',
      config: { group_by: 'status' },
    });
  });

  it('adds a goal widget with the selected goal id', async () => {
    const captured = stubDashboard();
    renderPage();
    await screen.findByRole('heading', { name: 'Sprint report' });
    fireEvent.click(screen.getByRole('button', { name: /Add widget/ }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Kind'), { target: { value: 'goal' } });
    const goalSelect = await within(dialog).findByLabelText('Goal');
    await waitFor(() =>
      expect(within(goalSelect).getByRole('option', { name: /Retention/ })).toBeInTheDocument(),
    );
    fireEvent.change(goalSelect, { target: { value: '5' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add widget' }));
    await waitFor(() => expect(captured.widgetPosts).toHaveLength(1));
    expect(captured.widgetPosts[0]).toEqual({
      kind: 'goal',
      config: { goal_id: 5 },
    });
  });

  it('edits the dashboard with its version', async () => {
    const captured = stubDashboard();
    renderPage();
    await screen.findByRole('heading', { name: 'Sprint report' });
    fireEvent.click(screen.getByRole('button', { name: /^Edit$/ }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), {
      target: { value: 'Renamed' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(captured.dashboardPatches).toHaveLength(1));
    expect(captured.dashboardPatches[0]).toMatchObject({ name: 'Renamed', version: 1 });
  });

  it('deletes a widget and the dashboard after confirmation', async () => {
    const captured = stubDashboard();
    renderPage();
    await screen.findByRole('heading', { name: 'Sprint report' });
    fireEvent.click(screen.getByRole('button', { name: 'Delete Tasks by status' }));
    let dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete widget' }));
    await waitFor(() => expect(captured.widgetDeletes).toBe(1));

    fireEvent.click(screen.getByRole('button', { name: /^Delete$/ }));
    dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete dashboard' }));
    await waitFor(() => expect(captured.dashboardDeletes).toBe(1));
  });

  it('hides write controls when the server says can_write is false', async () => {
    stubDashboard({ canWrite: false });
    renderPage();
    await screen.findByRole('heading', { name: 'Sprint report' });
    expect(screen.queryByRole('button', { name: /Add widget/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Edit$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Delete$/ })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Delete Tasks by status' }),
    ).not.toBeInTheDocument();
    // Per-user actions stay available to a read-only viewer.
    expect(screen.getByRole('button', { name: /Make default/ })).toBeInTheDocument();
  });
});

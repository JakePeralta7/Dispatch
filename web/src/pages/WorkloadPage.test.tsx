import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import {
  authRoutes,
  errorBody,
  installFetchStub,
  makeUser,
  parseBody,
  setCsrfCookie,
} from '../test/fetchStub';

const ISO = '2026-01-01T00:00:00Z';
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
const task = {
  id: 5,
  key: 'OPS-1',
  title: 'Ship workload',
  project_id: 1,
  project_name: 'Ops',
  status_id: 1,
  status_name: 'Todo',
  priority: 'high',
  due_date: '2026-03-03',
  estimate: 12,
  version: 3,
  assignee_ids: [2],
};
function workload(filters: Record<string, unknown> = {}) {
  return {
    scope: 'workspace',
    workspace_id: 1,
    project_id: null,
    granularity: 'week',
    date_from: '2026-03-02',
    date_to: '2026-03-08',
    estimate_unit: 'points',
    default_weekly_capacity: 40,
    can_manage: true,
    filters: {
      project_ids: [],
      status_ids: [],
      assignee_ids: [],
      priority: [],
      include_subtasks: false,
      include_unassigned: true,
      timezone: 'UTC',
      ...filters,
    },
    rows: [
      {
        user_id: 2,
        display_name: 'Bob',
        weekly_capacity: 10,
        capacity_total: 10,
        estimate_total: 12,
        open_tasks: 1,
        overdue_tasks: 1,
        over_capacity: true,
        is_override: true,
        buckets: [
          {
            start: '2026-03-02',
            end: '2026-03-08',
            capacity: 10,
            estimate_total: 12,
            open_tasks: 1,
            overdue_tasks: 1,
            over_capacity: true,
            tasks: [task],
            tasks_total: 1,
            tasks_truncated: false,
          },
        ],
      },
      {
        user_id: 1,
        display_name: 'Alice Admin',
        weekly_capacity: 40,
        capacity_total: 40,
        estimate_total: 0,
        open_tasks: 0,
        overdue_tasks: 0,
        over_capacity: false,
        is_override: false,
        buckets: [
          {
            start: '2026-03-02',
            end: '2026-03-08',
            capacity: 40,
            estimate_total: 0,
            open_tasks: 0,
            overdue_tasks: 0,
            over_capacity: false,
            tasks: [],
            tasks_total: 0,
            tasks_truncated: false,
          },
        ],
      },
      {
        user_id: null,
        display_name: 'Unassigned',
        weekly_capacity: null,
        capacity_total: 0,
        estimate_total: 2,
        open_tasks: 1,
        overdue_tasks: 0,
        over_capacity: false,
        is_override: false,
        buckets: [
          {
            start: '2026-03-02',
            end: '2026-03-08',
            capacity: 0,
            estimate_total: 2,
            open_tasks: 1,
            overdue_tasks: 0,
            over_capacity: false,
            tasks: [],
            tasks_total: 0,
            tasks_truncated: false,
          },
        ],
      },
    ],
    rows_truncated: false,
    estimate_total: 14,
    open_tasks: 2,
    generated_at: ISO,
  };
}

interface Captured {
  settings: Record<string, unknown>[];
  settingsGets: number;
  settingsConflicts: number;
  capacityPuts: { url: string; body: Record<string, unknown> }[];
  capacityDeletes: string[];
  taskPatches: { url: string; body: Record<string, unknown> }[];
  workloadUrls: string[];
}

function stubWorkload(options: { settingsConflict?: boolean } = {}): Captured {
  const captured: Captured = {
    settings: [],
    settingsGets: 0,
    settingsConflicts: 0,
    capacityPuts: [],
    capacityDeletes: [],
    taskPatches: [],
    workloadUrls: [],
  };
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/ws/tickets': () => ({ body: { ticket: 'ticket', expires_in: 60 } }),
    '/workspaces/1/members': () => ({
      body: {
        items: [
          {
            user_id: 1,
            username: 'alice',
            display_name: 'Alice Admin',
            role: 'owner',
            created_at: ISO,
          },
          {
            user_id: 2,
            username: 'bob',
            display_name: 'Bob',
            role: 'member',
            created_at: ISO,
          },
        ],
      },
    }),
    '/workspaces/1/workload/settings': (init) => {
      if ((init.method ?? 'GET') === 'PATCH') {
        const body = parseBody(init);
        captured.settings.push(body);
        if (options.settingsConflict) {
          captured.settingsConflicts += 1;
          return {
            status: 409,
            body: errorBody(
              'version_conflict',
              'Workload settings changed on the server; reload and retry (current version 3).',
            ),
          };
        }
        return {
          body: {
            workspace_id: 1,
            estimate_unit: body.estimate_unit,
            default_weekly_capacity: body.default_weekly_capacity,
            version: 3,
            updated_at: ISO,
          },
        };
      }
      captured.settingsGets += 1;
      return {
        body: {
          workspace_id: 1,
          estimate_unit: 'points',
          default_weekly_capacity: 40,
          version: 2,
          updated_at: ISO,
        },
      };
    },
    '/workspaces/1/workload/capacities': (init, url) => {
      const method = init.method ?? 'GET';
      if (method === 'PUT') {
        captured.capacityPuts.push({ url, body: parseBody(init) });
        return {
          body: {
            workspace_id: 1,
            user_id: 2,
            username: 'bob',
            display_name: 'Bob',
            weekly_capacity: 14,
            override_weekly_capacity: 14,
            is_override: true,
            version: 3,
            updated_at: ISO,
          },
        };
      }
      if (method === 'DELETE') {
        captured.capacityDeletes.push(url);
        return { status: 204, body: null };
      }
      return {
        body: {
          items: [
            {
              workspace_id: 1,
              user_id: 2,
              username: 'bob',
              display_name: 'Bob',
              weekly_capacity: 10,
              override_weekly_capacity: 10,
              is_override: true,
              version: 2,
              updated_at: ISO,
            },
          ],
        },
      };
    },
    '/workspaces/1/workload': (_init, url) => {
      captured.workloadUrls.push(url);
      return { body: workload() };
    },
    '/tasks/5': (init) => {
      captured.taskPatches.push({ url: '/tasks/5', body: parseBody(init) });
      return { body: { ...task, assignee_ids: [1], version: 4 } };
    },
    '/workspaces': () => ({ body: { items: [workspace] } }),
    '/projects': () => ({ body: { items: [project] } }),
  });
  return captured;
}

function renderPage(entry = '/workload') {
  render(
    <MemoryRouter initialEntries={[entry]}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('WorkloadPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('renders assignee load, over-capacity highlights and saves settings', async () => {
    const captured = stubWorkload();
    renderPage();
    expect(await screen.findByRole('heading', { name: /Workload & capacity/ })).toBeInTheDocument();
    const table = await screen.findByRole('table', { name: /Workload by assignee/ });
    expect(within(table).getByRole('rowheader', { name: /Bob/ })).toBeInTheDocument();
    expect(within(table).getByRole('rowheader', { name: /Unassigned/ })).toBeInTheDocument();
    expect(within(table).getAllByText('Over capacity').length).toBeGreaterThan(0);
    expect(within(table).getAllByText('12 points / 10 points').length).toBeGreaterThan(0);
    expect(within(table).getByText('2026-03-02')).toBeInTheDocument();
    expect(within(table).getByRole('button', { name: /OPS-1.*reassign/ })).toBeInTheDocument();

    fireEvent.change(await screen.findByLabelText('Estimate unit'), {
      target: { value: 'hours' },
    });
    fireEvent.change(screen.getByLabelText('Default weekly capacity'), {
      target: { value: '32' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }));
    await waitFor(() => expect(captured.settings).toHaveLength(1));
    expect(captured.settings[0]).toEqual({
      estimate_unit: 'hours',
      default_weekly_capacity: 32,
      version: 2,
    });
  });

  it('recovers from a settings 409 by refetching settings and the report', async () => {
    const captured = stubWorkload({ settingsConflict: true });
    renderPage();
    fireEvent.change(await screen.findByLabelText('Estimate unit'), {
      target: { value: 'hours' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }));
    await waitFor(() => expect(captured.settingsConflicts).toBe(1));
    // The stale version is not retried blindly: settings and the report are
    // refetched so the next save sends the current version.
    await waitFor(() => expect(captured.settingsGets).toBeGreaterThanOrEqual(2));
    await waitFor(() =>
      expect(
        captured.workloadUrls.filter((url) => url.includes('/workspaces/1/workload')).length,
      ).toBeGreaterThanOrEqual(2),
    );
  });

  it('points project-only users at their project workload page', async () => {
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser() })),
      '/ws/tickets': () => ({ body: { ticket: 'ticket', expires_in: 60 } }),
      '/workspaces': () => ({ body: { items: [] } }),
      '/projects': () => ({ body: { items: [project] } }),
    });
    renderPage();
    expect(
      await screen.findByRole('heading', { name: 'No workspace workload to show' }),
    ).toBeInTheDocument();
    expect(screen.getByText(/use its Workload button/)).toBeInTheDocument();
  });

  it('reassigns a task through the version-checked PATCH dialog', async () => {
    const captured = stubWorkload();
    renderPage();
    const chip = await screen.findByRole('button', { name: /OPS-1.*reassign/ });
    fireEvent.click(chip);
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Assign to'), { target: { value: '1' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reassign task' }));
    await waitFor(() => expect(captured.taskPatches).toHaveLength(1));
    expect(captured.taskPatches[0]).toEqual({
      url: '/tasks/5',
      body: { assignees: [1], version: 3 },
    });
  });

  it('reassigns by dragging a task chip onto another assignee row', async () => {
    const captured = stubWorkload();
    renderPage();
    const chip = await screen.findByRole('button', { name: /OPS-1.*reassign/ });
    const aliceRow = screen.getByRole('rowheader', { name: /Alice Admin/ }).closest('tr');
    expect(aliceRow).not.toBeNull();
    const dataTransfer = {
      effectAllowed: '',
      dropEffect: '',
      setData: vi.fn(),
    };
    fireEvent.dragStart(chip, { dataTransfer });
    fireEvent.dragOver(aliceRow as HTMLElement, { dataTransfer });
    fireEvent.drop(aliceRow as HTMLElement, { dataTransfer });
    await waitFor(() => expect(captured.taskPatches).toHaveLength(1));
    expect(captured.taskPatches[0].body).toEqual({ assignees: [1], version: 3 });
  });

  it('edits and clears a per-user capacity override', async () => {
    const captured = stubWorkload();
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Edit capacity for Bob' }));
    let dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Weekly capacity'), { target: { value: '14' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save capacity' }));
    await waitFor(() => expect(captured.capacityPuts).toHaveLength(1));
    expect(captured.capacityPuts[0].url).toContain('/workspaces/1/workload/capacities/2');
    expect(captured.capacityPuts[0].body).toEqual({ weekly_capacity: 14, version: 2 });

    fireEvent.click(await screen.findByRole('button', { name: 'Edit capacity for Bob' }));
    dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Clear override' }));
    await waitFor(() => expect(captured.capacityDeletes).toHaveLength(1));
    expect(captured.capacityDeletes[0]).toContain('/workspaces/1/workload/capacities/2');
    expect(captured.capacityDeletes[0]).toContain('version=2');
  });

  it('sends project and granularity filters in the API query', async () => {
    const captured = stubWorkload();
    renderPage();
    await screen.findByRole('table', { name: /Workload by assignee/ });
    fireEvent.change(screen.getByLabelText('Project'), { target: { value: '1' } });
    await waitFor(() =>
      expect(captured.workloadUrls.some((url) => url.includes('project_ids=1'))).toBe(true),
    );
    fireEvent.change(screen.getByLabelText('Buckets'), { target: { value: 'month' } });
    await waitFor(() =>
      expect(captured.workloadUrls.some((url) => url.includes('granularity=month'))).toBe(true),
    );
  });

  it('renders the project-scoped workload route', async () => {
    const captured = stubWorkload();
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser() })),
      '/ws/tickets': () => ({ body: { ticket: 'ticket', expires_in: 60 } }),
      '/workspaces/1/workload/settings': () => ({
        body: {
          workspace_id: 1,
          estimate_unit: 'points',
          default_weekly_capacity: 40,
          version: 2,
          updated_at: ISO,
        },
      }),
      '/workspaces/1/workload/capacities': () => ({
        body: {
          items: [
            {
              workspace_id: 1,
              user_id: 2,
              username: 'bob',
              display_name: 'Bob',
              weekly_capacity: 10,
              override_weekly_capacity: 10,
              is_override: true,
              version: 2,
              updated_at: ISO,
            },
          ],
        },
      }),
      '/projects/1/members': () => ({
        body: {
          items: [
            {
              user_id: 1,
              username: 'alice',
              display_name: 'Alice Admin',
              role: 'owner',
              created_at: ISO,
            },
          ],
        },
      }),
      '/projects/1/workload': (_init, url) => {
        captured.workloadUrls.push(url);
        return { body: { ...workload(), scope: 'project', project_id: 1 } };
      },
      '/projects/1': () => ({ body: project }),
      '/projects': () => ({ body: { items: [project] } }),
      '/workspaces': () => ({ body: { items: [workspace] } }),
    });
    renderPage('/projects/1/workload');
    expect(await screen.findByRole('heading', { name: /Ops workload/ })).toBeInTheDocument();
    expect(await screen.findByRole('table', { name: /Workload by assignee/ })).toBeInTheDocument();
    expect(captured.workloadUrls.some((url) => url.includes('/projects/1/workload'))).toBe(true);
  });
});

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient, type TaskRead } from '../api/hooks';
import { errorBody, installFetchStub, makeUser, setCsrfCookie } from '../test/fetchStub';

function isoOffset(days: number): string {
  const now = new Date();
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + days);
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

function makeTask(overrides: Partial<TaskRead>): TaskRead {
  return {
    id: 1,
    key: 'DSP-1',
    task_number: 1,
    project_id: 1,
    workspace_id: 1,
    board_id: 7,
    parent_task_id: null,
    approval_state: 'not_required',
    approval_pending: false,
    approval_approver_ids: [],
    my_approval_decision: null,
    title: 'Task',
    description_json: null,
    description_text: '',
    priority: 'none',
    status: {
      id: 10,
      name: 'Todo',
      color: null,
      position_key: 'a',
      category: 'todo',
      wip_limit: null,
      is_default: true,
    },
    status_id: 10,
    assignee: { id: 1, username: 'alice', display_name: 'Alice Admin' },
    assignee_id: 1,
    assignees: [
      { user: { id: 1, username: 'alice', display_name: 'Alice Admin' }, is_primary: true },
    ],
    creator_id: 2,
    due_date: null,
    start_date: null,
    estimate: null,
    reminder_lead_minutes: null,
    completed_at: null,
    position_key: 'p1',
    version: 1,
    custom_fields: null,
    is_milestone: false,
    is_blocked: false,
    blocked_by_count: 0,
    blocks_count: 0,
    subtask_total: 0,
    subtask_done: 0,
    attachment_count: 0,
    time_tracked_seconds: 0,
    tag_ids: [],
    watching: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

const doneStatus: TaskRead['status'] = {
  id: 30,
  name: 'Done',
  color: null,
  position_key: 'c',
  category: 'done',
  wip_limit: null,
  is_default: false,
};

function stubMyTasks(savedFilters: unknown[] = []) {
  return installFetchStub({
    '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': () => ({ body: makeUser() }),
    '/saved-filters': () => ({ body: { items: savedFilters } }),
    '/projects/1/tasks': () => ({
      body: {
        items: [
          makeTask({ id: 11, key: 'DSP-1', title: 'Overdue thing', due_date: isoOffset(-2) }),
          makeTask({ id: 12, key: 'DSP-2', title: 'Someday thing', due_date: null }),
          makeTask({
            id: 13,
            key: 'DSP-3',
            title: 'Finished thing',
            due_date: isoOffset(-1),
            status: doneStatus,
            status_id: 30,
          }),
        ],
      },
    }),
    '/projects/2/tasks': () => ({
      body: {
        items: [
          makeTask({
            id: 21,
            key: 'BETA-1',
            task_number: 1,
            project_id: 2,
            title: 'Today thing',
            due_date: isoOffset(0),
          }),
          makeTask({
            id: 22,
            key: 'BETA-2',
            task_number: 2,
            project_id: 2,
            title: 'This week thing',
            due_date: isoOffset(3),
          }),
        ],
      },
    }),
    '/projects': () => ({
      body: {
        items: [
          {
            id: 1,
            workspace_id: 1,
            name: 'Alpha Project',
            slug: 'alpha',
            key_prefix: 'DSP',
            description: null,
            is_archived: false,
            dependency_enforcement: 'warn',
            role: 'member',
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
          {
            id: 2,
            workspace_id: 1,
            name: 'Beta Project',
            slug: 'beta',
            key_prefix: 'BETA',
            description: null,
            is_archived: false,
            dependency_enforcement: 'warn',
            role: 'member',
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      },
    }),
  });
}

function renderMyTasks() {
  return render(
    <MemoryRouter initialEntries={['/my-tasks']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('MyTasksPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('groups assigned tasks across projects by due date and hides completed ones', async () => {
    stubMyTasks();
    renderMyTasks();

    expect(await screen.findByRole('heading', { name: /Overdue/ })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /Today/ })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /This week/ })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /No date/ })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Later/ })).not.toBeInTheDocument();

    expect(screen.getByText('Overdue thing')).toBeInTheDocument();
    expect(screen.getByText('Today thing')).toBeInTheDocument();
    expect(screen.getByText('This week thing')).toBeInTheDocument();
    expect(screen.getByText('Someday thing')).toBeInTheDocument();
    expect(screen.queryByText('Finished thing')).not.toBeInTheDocument();

    const todayLink = screen.getByRole('link', { name: /Today thing/ });
    expect(todayLink).toHaveAttribute('href', '/projects/2?task=21');
  });
});

describe('MyTasksPage failures and archived projects', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows a banner naming the failed project while rendering the rest, and Retry refetches it', async () => {
    let betaCalls = 0;
    installFetchStub({
      '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
      '/auth/csrf': () => {
        setCsrfCookie('test-csrf');
        return { body: { csrf_token: 'test-csrf' } };
      },
      '/auth/me': () => ({ body: makeUser() }),
      '/projects/1/tasks': () => ({
        body: {
          items: [
            makeTask({ id: 11, key: 'DSP-1', title: 'Overdue thing', due_date: isoOffset(-2) }),
          ],
        },
      }),
      '/projects/2/tasks': () => {
        betaCalls += 1;
        if (betaCalls === 1) {
          return { status: 404, body: errorBody('not_found', 'Not Found') };
        }
        return {
          body: {
            items: [
              makeTask({
                id: 21,
                key: 'BETA-1',
                task_number: 1,
                project_id: 2,
                title: 'Recovered thing',
                due_date: isoOffset(0),
              }),
            ],
          },
        };
      },
      '/projects': () => ({
        body: {
          items: [
            {
              id: 1,
              workspace_id: 1,
              name: 'Alpha Project',
              slug: 'alpha',
              key_prefix: 'DSP',
              description: null,
              is_archived: false,
              dependency_enforcement: 'warn',
              role: 'member',
              created_at: '2026-01-01T00:00:00Z',
              updated_at: '2026-01-01T00:00:00Z',
            },
            {
              id: 2,
              workspace_id: 1,
              name: 'Beta Project',
              slug: 'beta',
              key_prefix: 'BETA',
              description: null,
              is_archived: false,
              dependency_enforcement: 'warn',
              role: 'member',
              created_at: '2026-01-01T00:00:00Z',
              updated_at: '2026-01-01T00:00:00Z',
            },
          ],
        },
      }),
    });
    renderMyTasks();

    // Successful project renders normally while the failure is bannered.
    expect(await screen.findByText('Overdue thing')).toBeInTheDocument();
    expect(await screen.findByText(/Couldn.t load tasks for Beta Project/)).toBeInTheDocument();
    expect(screen.queryByText('Recovered thing')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Recovered thing')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(/Couldn.t load tasks/)).not.toBeInTheDocument());
  });

  it('excludes archived projects from the fan-out entirely', async () => {
    let gammaCalled = false;
    installFetchStub({
      '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
      '/auth/csrf': () => {
        setCsrfCookie('test-csrf');
        return { body: { csrf_token: 'test-csrf' } };
      },
      '/auth/me': () => ({ body: makeUser() }),
      '/projects/3/tasks': () => {
        gammaCalled = true;
        return {
          body: {
            items: [
              makeTask({
                id: 31,
                key: 'GAMMA-1',
                task_number: 1,
                project_id: 3,
                title: 'Gamma thing',
                due_date: isoOffset(-1),
              }),
            ],
          },
        };
      },
      '/projects/1/tasks': () => ({
        body: {
          items: [
            makeTask({ id: 11, key: 'DSP-1', title: 'Overdue thing', due_date: isoOffset(-2) }),
          ],
        },
      }),
      '/projects': () => ({
        body: {
          items: [
            {
              id: 1,
              workspace_id: 1,
              name: 'Alpha Project',
              slug: 'alpha',
              key_prefix: 'DSP',
              description: null,
              is_archived: false,
              dependency_enforcement: 'warn',
              role: 'member',
              created_at: '2026-01-01T00:00:00Z',
              updated_at: '2026-01-01T00:00:00Z',
            },
            {
              id: 3,
              workspace_id: 1,
              name: 'Gamma Project',
              slug: 'gamma',
              key_prefix: 'GAMMA',
              description: null,
              is_archived: true,
              dependency_enforcement: 'warn',
              role: 'member',
              created_at: '2026-01-01T00:00:00Z',
              updated_at: '2026-01-01T00:00:00Z',
            },
          ],
        },
      }),
    });
    renderMyTasks();

    expect(await screen.findByText('Overdue thing')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Gamma thing')).not.toBeInTheDocument());
    expect(gammaCalled).toBe(false);
  });

  it('honours a saved filter project scope (fix round 1)', async () => {
    stubMyTasks([
      {
        id: 5,
        name: 'Alpha only',
        project_id: 1,
        criteria: {},
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ]);
    renderMyTasks();

    // Before applying: tasks from both projects are listed.
    expect(await screen.findByText('Today thing')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Alpha only' }));
    await waitFor(() => expect(screen.queryByText('Today thing')).not.toBeInTheDocument());
    expect(screen.getByText('Overdue thing')).toBeInTheDocument();
    expect(screen.queryByText('This week thing')).not.toBeInTheDocument();
  });
});

import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient, type TaskRead } from '../api/hooks';
import { installFetchStub, makeUser, setCsrfCookie } from '../test/fetchStub';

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
    creator_id: 2,
    due_date: null,
    start_date: null,
    estimate: null,
    completed_at: null,
    position_key: 'p1',
    version: 1,
    custom_fields: null,
    subtask_total: 0,
    subtask_done: 0,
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

function stubMyTasks() {
  return installFetchStub({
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
    expect(todayLink).toHaveAttribute('href', '/projects/2');
  });
});

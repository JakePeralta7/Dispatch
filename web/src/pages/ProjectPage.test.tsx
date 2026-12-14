import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient, type StatusSummary, type TaskRead } from '../api/hooks';
import { expectNoSeriousAxeViolations } from '../test/axe';
import { errorBody, installFetchStub, makeUser, parseBody, setCsrfCookie } from '../test/fetchStub';

const TODO: StatusSummary = {
  id: 10,
  name: 'Todo',
  color: 'gray',
  position_key: 'a',
  category: 'todo',
  wip_limit: null,
  is_default: true,
};
const DOING: StatusSummary = {
  id: 20,
  name: 'In Progress',
  color: null,
  position_key: 'b',
  category: 'in_progress',
  wip_limit: 1,
  is_default: false,
};
const DONE: StatusSummary = {
  id: 30,
  name: 'Done',
  color: null,
  position_key: 'c',
  category: 'done',
  wip_limit: null,
  is_default: false,
};

function isoOffset(days: number): string {
  const now = new Date();
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + days);
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

function makeTask(overrides: Partial<TaskRead>): TaskRead {
  const status = overrides.status ?? TODO;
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
    status,
    status_id: status.id,
    assignee: null,
    assignee_id: null,
    creator_id: 1,
    due_date: null,
    start_date: null,
    estimate: null,
    completed_at: null,
    position_key: 'p1',
    version: 3,
    custom_fields: null,
    subtask_total: 0,
    subtask_done: 0,
    attachment_count: 0,
    tag_ids: [],
    watching: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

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

interface StubOptions {
  archived?: boolean;
  move?: (init: RequestInit) => { status?: number; body: unknown };
  /** Effective project role in the `/projects/1` body (default member). */
  role?: string;
}

function stubProjectPage(options: StubOptions = {}) {
  const state = {
    todo: [
      makeTask({
        id: 11,
        key: 'DSP-1',
        task_number: 1,
        title: 'Fix the thing',
        priority: 'high',
        due_date: isoOffset(-1),
        subtask_total: 5,
        subtask_done: 2,
        watching: true,
        assignee: { id: 9, username: 'alice', display_name: 'Alice Lee' },
        assignee_id: 9,
      }),
      makeTask({ id: 12, key: 'DSP-2', task_number: 2, title: 'Second todo' }),
    ],
    doing: [
      makeTask({ id: 13, key: 'DSP-3', task_number: 3, title: 'Doing one', status: DOING }),
      makeTask({ id: 14, key: 'DSP-4', task_number: 4, title: 'Doing two', status: DOING }),
    ],
    done: [makeTask({ id: 15, key: 'DSP-5', task_number: 5, title: 'Done one', status: DONE })],
  };
  const captured: {
    moveBody?: Record<string, unknown>;
    createBody?: Record<string, unknown>;
    columnsCalls: number;
  } = { columnsCalls: 0 };

  const column = (status: StatusSummary, tasks: TaskRead[]) => ({
    status,
    wip_limit: status.wip_limit,
    task_count: tasks.length,
    tasks,
  });
  const columnsBody = () => ({
    board_id: 7,
    project_id: 1,
    columns: [column(TODO, state.todo), column(DOING, state.doing), column(DONE, state.done)],
  });
  const allTasks = [...state.todo, ...state.doing, ...state.done];

  const fetchMock = installFetchStub({
    '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': () => ({ body: makeUser() }),
    '/ws/tickets': () => ({ body: { ticket: 'ws-ticket', expires_in: 60 } }),
    '/activity': () => ({ body: { items: [] } }),
    '/members': () => ({
      body: {
        items: [
          {
            user_id: 9,
            username: 'alice',
            display_name: 'Alice Lee',
            role: 'owner',
            created_at: '2026-01-01T00:00:00Z',
          },
          {
            user_id: 10,
            username: 'mina',
            display_name: 'Mina Park',
            role: 'member',
            created_at: '2026-01-01T00:00:00Z',
          },
        ],
      },
    }),
    '/columns': () => {
      captured.columnsCalls += 1;
      return { body: columnsBody() };
    },
    '/boards': () => ({
      body: {
        items: [
          {
            id: 7,
            project_id: 1,
            name: 'Board',
            is_default: true,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      },
    }),
    '/move': (init) => {
      captured.moveBody = parseBody(init);
      if (options.move) return options.move(init);
      return { body: makeTask({ id: 11, status: DONE, status_id: 30 }) };
    },
    '/comments': () => ({ body: { items: [] } }),
    '/tags': () => ({ body: { items: [] } }),
    '/tasks/11': () => ({
      body: {
        ...(state.todo[0] as TaskRead),
        subtasks: [],
        watcher_ids: [],
        watchers: [],
        tags: [],
        relations: [],
      },
    }),
    '/tasks': (init) => {
      if ((init.method ?? 'GET') === 'POST') {
        captured.createBody = parseBody(init);
        const created = makeTask({
          id: 99,
          key: 'DSP-99',
          task_number: 99,
          title: String(captured.createBody.title ?? 'Created'),
        });
        state.todo = [...state.todo, created];
        return { status: 201, body: created };
      }
      return { body: { items: allTasks } };
    },
    '/projects/1': () => ({
      body: {
        id: 1,
        workspace_id: 1,
        name: 'Alpha Project',
        slug: 'alpha',
        key_prefix: 'DSP',
        description: null,
        is_archived: options.archived === true,
        role: options.role ?? 'member',
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    }),
  });
  vi.stubGlobal('WebSocket', FakeWebSocket);
  return { captured, fetchMock, state };
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('ProjectPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('renders board columns and cards from the columns payload', async () => {
    stubProjectPage();
    renderAt('/projects/1');

    expect(await screen.findByRole('heading', { name: 'Todo' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'In Progress' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Done' })).toBeInTheDocument();

    const todoColumn = screen.getByRole('region', { name: 'Todo' });
    expect(within(todoColumn).getByText('DSP-1')).toBeInTheDocument();
    expect(within(todoColumn).getByText('Fix the thing')).toBeInTheDocument();
    expect(within(todoColumn).getByText('High')).toBeInTheDocument();
    expect(within(todoColumn).getByText('2/5')).toBeInTheDocument();
    expect(within(todoColumn).getByText(/Overdue/)).toBeInTheDocument();
    // WIP over-limit column (2 tasks, limit 1) is flagged, not blocked.
    const doingColumn = screen.getByRole('region', { name: 'In Progress' });
    expect(within(doingColumn).getByText('1 WIP limit')).toBeInTheDocument();
    expect(within(doingColumn).getByText('Doing one')).toBeInTheDocument();
  });

  it('move-menu path calls the move endpoint with append neighbours and version', async () => {
    const { captured } = stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole('button', { name: 'Task actions for DSP-1' }));
    expect(await screen.findByText('Move to status…')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Done' }));

    await waitFor(() => expect(captured.moveBody).toBeDefined());
    expect(captured.moveBody).toEqual({
      status_id: 30,
      version: 3,
      after_task_id: 15,
    });
  });

  it('board card click opens detail but menu button click does not', async () => {
    stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Task actions for DSP-1' }));
    expect(screen.queryByLabelText('Title')).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('Fix the thing'));
    expect(await screen.findByLabelText('Title', {}, { timeout: 5000 })).toHaveValue(
      'Fix the thing',
    );
  });

  it('card menu Open item opens the detail', async () => {
    stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole('button', { name: 'Task actions for DSP-1' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Open' }));

    expect(await screen.findByLabelText('Title', {}, { timeout: 5000 })).toHaveValue(
      'Fix the thing',
    );
  });

  it('Enter on the focused card opens detail instead of lifting a drag', async () => {
    stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    const card = screen.getByText('Fix the thing').closest('[role="button"]');
    expect(card).not.toBeNull();
    fireEvent.keyDown(card as HTMLElement, { key: 'Enter' });

    expect(await screen.findByLabelText('Title', {}, { timeout: 5000 })).toHaveValue(
      'Fix the thing',
    );
  });

  it('rolls back and shows ConflictPanel with Reload on a 409 version conflict', async () => {
    stubProjectPage({
      move: () => ({
        status: 409,
        body: errorBody('version_conflict', 'Version conflict: current version is 4.'),
      }),
    });
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole('button', { name: 'Task actions for DSP-1' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Done' }));

    expect(await screen.findByText(/Version conflict/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument();
    const todoColumn = screen.getByRole('region', { name: 'Todo' });
    await waitFor(() => {
      expect(within(todoColumn).getByText('Fix the thing')).toBeInTheDocument();
    });
    expect(
      within(screen.getByRole('region', { name: 'Done' })).queryByText('Fix the thing'),
    ).not.toBeInTheDocument();
  });

  it('quick-create submits with the column status and refreshes the board', async () => {
    const { captured } = stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();
    const callsBefore = captured.columnsCalls;

    fireEvent.click(screen.getByRole('button', { name: 'Add task to Todo' }));
    const input = await screen.findByLabelText('New task title in Todo');
    fireEvent.change(input, { target: { value: 'Brand new task' } });
    const form = input.closest('form');
    expect(form).not.toBeNull();
    fireEvent.submit(form as HTMLFormElement);

    expect(await screen.findByText('Brand new task')).toBeInTheDocument();
    expect(captured.createBody).toMatchObject({
      title: 'Brand new task',
      status_id: 10,
      board_id: 7,
    });
    await waitFor(() => expect(captured.columnsCalls).toBeGreaterThan(callsBefore));
  });

  it('list view row click selects and opens that task', async () => {
    stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'List' }));
    // Key cell is presentation text — the DataTable row itself is the
    // click/keyboard target (row click selects and opens the task).
    const firstKey = await screen.findByText('DSP-1');
    fireEvent.click(firstKey);
    const firstRow = firstKey.closest('tr');
    await waitFor(() => expect(firstRow?.className).toContain('bg-accent-50'));
    // Task 10: the row click also opens the detail slideover.
    expect(await screen.findByLabelText('Title', {}, { timeout: 5000 })).toHaveValue(
      'Fix the thing',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));

    const secondKey = await screen.findByText('DSP-2');
    fireEvent.click(secondKey);
    await waitFor(() => expect(firstRow?.className).not.toContain('bg-accent-50'));
    expect(secondKey.closest('tr')?.className).toContain('bg-accent-50');
  });

  it('narrow-width board notice offers the list view fallback', async () => {
    stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();
    expect(screen.getByText(/Board drag is easiest on a wider screen/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Switch to list view' }));
    expect(await screen.findByText('DSP-1')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Switch to list view' })).not.toBeInTheDocument();
  });

  it('project list view has no serious axe violations', async () => {
    stubProjectPage();
    const { container } = renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Switch to list view' }));
    expect(await screen.findByText('DSP-1')).toBeInTheDocument();
    await expectNoSeriousAxeViolations(container);
  });

  it('archived project shows the banner and disables create/move affordances', async () => {
    stubProjectPage({ archived: true });
    renderAt('/projects/1');
    expect(await screen.findByText(/archived/)).toBeInTheDocument();
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'New task' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Add task to Todo' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Task actions for DSP-1' })).toBeDisabled();
  });

  it('deep link ?task= opens the detail slideover on load', async () => {
    stubProjectPage();
    renderAt('/projects/1?task=11');

    expect(await screen.findByLabelText('Title', {}, { timeout: 5000 })).toHaveValue(
      'Fix the thing',
    );
    expect(screen.getByLabelText('Status')).toHaveValue('10');
  });
});

describe('HomePage picker', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('lists visible projects linking to their boards', async () => {
    installFetchStub({
      '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
      '/auth/csrf': () => {
        setCsrfCookie('test-csrf');
        return { body: { csrf_token: 'test-csrf' } };
      },
      '/auth/me': () => ({ body: makeUser() }),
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
              is_archived: true,
              role: 'viewer',
              created_at: '2026-01-01T00:00:00Z',
              updated_at: '2026-01-01T00:00:00Z',
            },
          ],
        },
      }),
    });
    renderAt('/');
    const link = await screen.findByRole('link', { name: /Alpha Project/ });
    expect(link).toHaveAttribute('href', '/projects/1');
    expect(screen.getByText('DSP')).toBeInTheDocument();
    expect(screen.getByText('Archived')).toBeInTheDocument();
  });

  it('shows export buttons to members (fix round 1)', async () => {
    stubProjectPage();
    renderAt('/projects/1');
    const jsonLink = await screen.findByRole('link', { name: 'Export JSON' });
    expect(jsonLink).toHaveAttribute('href', '/api/v1/projects/1/export?format=json');
    expect(screen.getByRole('link', { name: 'Export CSV' })).toHaveAttribute(
      'href',
      '/api/v1/projects/1/export?format=csv',
    );
  });

  it('hides export buttons from viewers (fix round 1)', async () => {
    stubProjectPage({ role: 'viewer' });
    renderAt('/projects/1');
    expect(await screen.findByRole('heading', { name: 'Alpha Project' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Export JSON' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Export CSV' })).not.toBeInTheDocument();
  });
});

import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import {
  createQueryClient,
  type SavedFilterRead,
  type StatusSummary,
  type TaskRead,
} from '../api/hooks';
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
    approval_state: 'not_required',
    approval_pending: false,
    approval_approver_ids: [],
    my_approval_decision: null,
    title: 'Task',
    description_json: null,
    description_text: '',
    priority: 'none',
    status,
    status_id: status.id,
    assignee: null,
    assignee_id: null,
    assignees: [],
    creator_id: 1,
    due_date: null,
    start_date: null,
    estimate: null,
    reminder_lead_minutes: null,
    completed_at: null,
    position_key: 'p1',
    version: 3,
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
  /** Effective workspace role in the `/workspaces` body (default member). */
  workspaceRole?: string;
  /** Make every bulk item after the first a version conflict. */
  bulkConflict?: boolean;
  /** Overrides merged into the stubbed saved view. */
  savedView?: Partial<SavedFilterRead>;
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
        assignees: [
          { user: { id: 9, username: 'alice', display_name: 'Alice Lee' }, is_primary: true },
        ],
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
    bulkBodies: Record<string, unknown>[];
    deletedIds: number[];
    duplicatedIds: number[];
    restoredIds: number[];
    patchBody?: Record<string, unknown>;
    columnsCalls: number;
    tasksUrls: string[];
  } = {
    bulkBodies: [],
    deletedIds: [],
    duplicatedIds: [],
    restoredIds: [],
    columnsCalls: 0,
    tasksUrls: [],
  };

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
    '/workspaces': () => ({
      body: {
        items: [
          {
            id: 1,
            name: 'Alpha Workspace',
            slug: 'alpha',
            description: null,
            role: options.workspaceRole ?? 'member',
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      },
    }),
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
    '/bulk': (init) => {
      const payload = parseBody(init);
      captured.bulkBodies.push(payload);
      const items = (payload.items as { task_id: number }[] | undefined) ?? [];
      const undoFor = (taskId: number) => {
        if (payload.operation === 'delete') return { operation: 'restore', task_id: taskId };
        if (payload.operation === 'restore') {
          return { operation: 'delete', task_id: taskId, expected_version: 6 };
        }
        return {
          operation: 'update',
          task_id: taskId,
          expected_version: 4,
          fields: { status_id: 10 },
        };
      };
      const results = items.map((item, index) => ({
        task_id: item.task_id,
        outcome: index === 0 ? 'success' : options.bulkConflict ? 'conflict' : 'success',
        code: index === 0 ? null : options.bulkConflict ? 'version_conflict' : null,
        message:
          index === 0
            ? null
            : options.bulkConflict
              ? 'Version conflict: current version is 5.'
              : null,
        current_version: index === 0 ? null : options.bulkConflict ? 5 : null,
        undo: index === 0 || !options.bulkConflict ? undoFor(item.task_id) : null,
      }));
      const succeeded = results.filter((item) => item.outcome === 'success').length;
      const conflicts = results.filter((item) => item.outcome === 'conflict').length;
      return {
        body: {
          operation: payload.operation,
          results,
          succeeded,
          conflicts,
          failed: results.length - succeeded - conflicts,
        },
      };
    },
    '/comments': () => ({ body: { items: [] } }),
    '/tags': () => ({ body: { items: [] } }),
    '/saved-filters': () => ({
      body: {
        items: [
          {
            id: 5,
            name: 'Doing only',
            project_id: 1,
            criteria: { status_ids: [20] },
            layout: 'list',
            sort: null,
            group_by: null,
            visible_columns: [],
            sharing: 'private',
            owner_id: 1,
            owner_display_name: 'Alice Admin',
            is_default: false,
            version: 1,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
            ...options.savedView,
          },
        ],
      },
    }),
    '/restore': () => {
      captured.restoredIds.push(11);
      return { body: makeTask({ id: 11, title: 'Fix the thing' }) };
    },
    '/duplicate': () => {
      captured.duplicatedIds.push(11);
      return {
        status: 201,
        body: makeTask({ id: 77, key: 'DSP-77', task_number: 77, title: 'Fix the thing (copy)' }),
      };
    },
    '/tasks/11': (init) => {
      if ((init.method ?? 'GET') === 'DELETE') {
        captured.deletedIds.push(11);
        return { status: 204, body: {} };
      }
      if ((init.method ?? 'GET') === 'PATCH') {
        captured.patchBody = parseBody(init);
        return { body: { ...(state.todo[0] as TaskRead), ...captured.patchBody } };
      }
      return {
        body: {
          ...(state.todo[0] as TaskRead),
          subtasks: [],
          watcher_ids: [],
          watchers: [],
          tags: [],
          relations: [],
        },
      };
    },
    '/tasks': (init, url) => {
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
      captured.tasksUrls.push(url);
      // The harness mirrors the server status_id replay so list-view
      // assertions see filtered rows; every other filter param reaches
      // the server verbatim in the captured URL (asserted in tests).
      const statusIds = new URLSearchParams(url.split('?')[1] ?? '').getAll('status_id');
      const items =
        statusIds.length === 0
          ? allTasks
          : allTasks.filter((task) => statusIds.includes(String(task.status_id)));
      return { body: { items } };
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
        dependency_enforcement: 'warn',
        role: options.role ?? 'member',
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    }),
  });
  vi.stubGlobal('WebSocket', FakeWebSocket);
  return { captured, fetchMock, state };
}

/** Location/history probe for the URL-state tests (Task 47). */
function RouteProbe() {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <div>
      <span data-testid="route-search">{location.search}</span>
      <span data-testid="route-path">{location.pathname}</span>
      <button type="button" onClick={() => navigate(-1)}>
        Back
      </button>
      <button type="button" onClick={() => navigate(1)}>
        Forward
      </button>
    </div>
  );
}

function renderAtWithProbe(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <RouteProbe />
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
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
    // Table + mobile card both render the key; pick the table-row occurrence.
    const firstKey =
      (await screen.findAllByText('DSP-1')).find((el) => el.closest('tr')) ??
      ((await screen.findAllByText('DSP-1'))[0] as HTMLElement);
    fireEvent.click(firstKey);
    const firstRow = firstKey.closest('tr');
    await waitFor(() => expect(firstRow?.className).toContain('bg-accent-50'));
    // Task 10: the row click also opens the detail slideover.
    expect(await screen.findByLabelText('Title', {}, { timeout: 5000 })).toHaveValue(
      'Fix the thing',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));

    const secondKey =
      (await screen.findAllByText('DSP-2')).find((el) => el.closest('tr')) ??
      ((await screen.findAllByText('DSP-2'))[0] as HTMLElement);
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
    expect((await screen.findAllByText('DSP-1')).length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: 'Switch to list view' })).not.toBeInTheDocument();
  });

  it('project list view has no serious axe violations', async () => {
    stubProjectPage();
    const { container } = renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Switch to list view' }));
    expect((await screen.findAllByText('DSP-1')).length).toBeGreaterThan(0);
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

  it('deep-link filters restore the filtered board and write nothing on mount', async () => {
    const { captured } = stubProjectPage();
    renderAtWithProbe('/projects/1?status_id=20');

    expect(await screen.findByText('Doing one')).toBeInTheDocument();
    const todoColumn = screen.getByRole('region', { name: 'Todo' });
    expect(within(todoColumn).queryByText('Fix the thing')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'In Progress' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    // No mount-time param writes: the URL is exactly the bookmarked one.
    expect(screen.getByTestId('route-search')).toHaveTextContent('?status_id=20');
    // The list-view server replay carries the same filter param.
    await waitFor(() =>
      expect(captured.tasksUrls.some((url) => url.includes('status_id=20'))).toBe(true),
    );
  });

  it('deep-link filters + ?task= restores filtered board and open detail identically', async () => {
    stubProjectPage();
    renderAtWithProbe('/projects/1?status_id=10&task=11');

    expect(await screen.findByLabelText('Title', {}, { timeout: 5000 })).toHaveValue(
      'Fix the thing',
    );
    expect(screen.getByTestId('route-search')).toHaveTextContent('?status_id=10&task=11');
    // The open slideover hides the board from the accessibility tree, so
    // assert the filtered board after closing it (close removes ?task=
    // with its pre-existing replace semantics, filters untouched).
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    await waitFor(() =>
      expect(screen.getByTestId('route-search')).toHaveTextContent('?status_id=10'),
    );
    const todoColumn = await screen.findByRole('region', { name: 'Todo' });
    expect(within(todoColumn).getByText('Fix the thing')).toBeInTheDocument();
    const doingColumn = screen.getByRole('region', { name: 'In Progress' });
    expect(within(doingColumn).queryByText('Doing one')).not.toBeInTheDocument();
  });

  it('default mount writes no search params', async () => {
    stubProjectPage();
    renderAtWithProbe('/projects/1');

    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();
    expect(screen.getByTestId('route-search')).toHaveTextContent('');
  });

  it('discrete UI filter change pushes params; Back/Forward walk the filter history', async () => {
    stubProjectPage();
    renderAtWithProbe('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'In Progress' }));
    await waitFor(() =>
      expect(screen.getByTestId('route-search')).toHaveTextContent('?status_id=20'),
    );
    expect(await screen.findByText('Doing one')).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: 'Todo' })).queryByText('Fix the thing'),
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    await waitFor(() => expect(screen.getByTestId('route-search')).toHaveTextContent(''));
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Forward' }));
    await waitFor(() =>
      expect(screen.getByTestId('route-search')).toHaveTextContent('?status_id=20'),
    );
    expect(await screen.findByText('Doing one')).toBeInTheDocument();
  });

  it('text search writes ?q= with replace semantics (Back is a no-op after typing)', async () => {
    stubProjectPage();
    renderAtWithProbe('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    const input = screen.getByLabelText('Filter tasks by text');
    fireEvent.change(input, { target: { value: 'Second' } });
    await waitFor(() => expect(screen.getByTestId('route-search')).toHaveTextContent('q=Second'));
    expect(await screen.findByText('Second todo')).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: 'Todo' })).queryByText('Fix the thing'),
    ).not.toBeInTheDocument();

    // Typing replaced the single history entry, so Back cannot leave it.
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    await act(async () => {});
    expect(screen.getByTestId('route-search')).toHaveTextContent('q=Second');
    expect(input).toHaveValue('Second');
  });

  it('board <-> list switch preserves param-driven filters and writes ?view=list', async () => {
    stubProjectPage();
    renderAtWithProbe('/projects/1?status_id=20');
    expect(await screen.findByText('Doing one')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'List' }));
    expect((await screen.findAllByText('DSP-3')).length).toBeGreaterThan(0);
    expect(screen.queryByText('DSP-1')).not.toBeInTheDocument();
    await waitFor(() => {
      const params = new URLSearchParams(screen.getByTestId('route-search').textContent ?? '');
      expect(params.getAll('status_id')).toEqual(['20']);
      expect(params.get('view')).toBe('list');
    });

    fireEvent.click(screen.getByRole('tab', { name: 'Board' }));
    expect(await screen.findByText('Doing one')).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: 'Todo' })).queryByText('Fix the thing'),
    ).not.toBeInTheDocument();
    await waitFor(() => {
      const params = new URLSearchParams(screen.getByTestId('route-search').textContent ?? '');
      expect(params.getAll('status_id')).toEqual(['20']);
      expect(params.get('view')).toBeNull();
    });
  });

  it('deep-link ?view=list restores the list view', async () => {
    stubProjectPage();
    renderAtWithProbe('/projects/1?view=list');

    expect((await screen.findAllByText('DSP-1')).length).toBeGreaterThan(0);
    // List view, not board: no board column regions are rendered.
    expect(screen.queryByRole('region', { name: 'Todo' })).not.toBeInTheDocument();
    expect(screen.getByTestId('route-search')).toHaveTextContent('?view=list');
  });

  it('flags a watcher filter the board cannot evaluate instead of silently ignoring it', async () => {
    stubProjectPage();
    renderAtWithProbe('/projects/1?watcher=99');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();
    expect(
      await screen.findByText(/watcher filter for another user applies to the list view only/),
    ).toBeInTheDocument();
  });

  it('restores ?sort= on the list view and writes sort changes to the URL', async () => {
    const { captured } = stubProjectPage();
    renderAtWithProbe('/projects/1?sort=priority:desc');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();
    await waitFor(() =>
      expect(captured.tasksUrls.some((url) => url.includes('sort=priority:desc'))).toBe(true),
    );
    // Sort is a list-view control: the board hides it.
    expect(screen.queryByLabelText('Sort by')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'List' }));
    expect(await screen.findByLabelText('Sort by')).toHaveValue('priority');
    expect(screen.getByLabelText('Direction')).toHaveValue('desc');

    fireEvent.change(screen.getByLabelText('Sort by'), { target: { value: 'due_date' } });
    await waitFor(() =>
      expect(screen.getByTestId('route-search')).toHaveTextContent('sort=due_date%3Aasc'),
    );
  });

  it('invalid/stale params fall back to defaults per-param without wedging the board', async () => {
    stubProjectPage();
    renderAtWithProbe(
      '/projects/1?status_category=bogus&due=someday&assignee_id=abc&status_id=oops&status_id=20&tag_id=nope&view=grid',
    );

    // Only the valid status_id=20 subset applies; everything else defaults.
    expect(await screen.findByText('Doing one')).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: 'Todo' })).queryByText('Fix the thing'),
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText('Category')).toHaveValue('');
    expect(screen.getByLabelText('Due')).toHaveValue('');
    expect(screen.getByLabelText('Assignee')).toHaveValue('');
    expect(screen.getByLabelText('Filter tasks by text')).toHaveValue('');
    // Invalid view falls back to the board; mount leaves the URL untouched.
    expect(screen.getByRole('tab', { name: 'Board' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('route-search')).toHaveTextContent('status_category=bogus');
  });

  it('saved-filter apply materialises criteria into params; editing afterwards has no stale saved marker', async () => {
    stubProjectPage();
    renderAtWithProbe('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(await screen.findByRole('button', { name: 'Doing only' }));
    await waitFor(() =>
      expect(screen.getByTestId('route-search')).toHaveTextContent('?status_id=20'),
    );
    // The view applies its layout too, so the list renders the row twice
    // (table + mobile card) exactly like the other list-view tests.
    expect((await screen.findAllByText('Doing one')).length).toBeGreaterThan(0);
    // Model: no ?saved= marker exists to claim the saved filter is active.
    expect(screen.getByTestId('route-search').textContent).not.toContain('saved=');

    // Editing after applying just edits the materialised params.
    fireEvent.click(screen.getByRole('button', { name: 'Todo' }));
    await waitFor(() => {
      const params = new URLSearchParams(screen.getByTestId('route-search').textContent ?? '');
      expect(params.getAll('status_id')).toEqual(['20', '10']);
    });
    expect((await screen.findAllByText('Fix the thing')).length).toBeGreaterThan(0);
    expect(screen.getByTestId('route-search').textContent).not.toContain('saved=');
  });

  it('applies the default saved view once when the URL has no view state', async () => {
    stubProjectPage({ savedView: { is_default: true } });
    renderAtWithProbe('/projects/1');
    await waitFor(() =>
      expect(screen.getByTestId('route-search')).toHaveTextContent('status_id=20'),
    );
    const params = new URLSearchParams(screen.getByTestId('route-search').textContent ?? '');
    expect(params.get('view')).toBe('list');
  });

  it('keeps calendar period state in the URL and reschedules with a version-checked patch', async () => {
    const { captured } = stubProjectPage();
    renderAtWithProbe('/projects/1?view=calendar');
    const grid = await screen.findByTestId('calendar-grid');

    // Drag target dialog (keyboard path) writes due_date + the loaded version.
    fireEvent.click(within(grid).getAllByRole('button', { name: 'Reschedule DSP-1' })[0]);
    const dateInput = await screen.findByLabelText('New due date');
    fireEvent.change(dateInput, { target: { value: '2026-01-20' } });
    fireEvent.click(screen.getByTestId('calendar-reschedule-save'));
    await waitFor(() =>
      expect(captured.patchBody).toMatchObject({ due_date: '2026-01-20', version: 3 }),
    );

    fireEvent.click(screen.getByRole('tab', { name: 'Week' }));
    await waitFor(() =>
      expect(screen.getByTestId('route-search')).toHaveTextContent('calendar=week'),
    );
    const before = new URLSearchParams(screen.getByTestId('route-search').textContent ?? '').get(
      'date',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Next period' }));
    await waitFor(() => {
      const after = new URLSearchParams(screen.getByTestId('route-search').textContent ?? '').get(
        'date',
      );
      expect(after).not.toBe(before);
    });
  });

  it('keeps timeline zoom in the URL and edits dates with a version-checked patch', async () => {
    const { captured } = stubProjectPage();
    renderAtWithProbe('/projects/1?view=timeline');
    const bar = await screen.findByTestId('timeline-bar-11');
    expect(bar).toBeInTheDocument();

    fireEvent.click(within(bar).getByTestId('timeline-task-11'));
    const due = await screen.findByLabelText(/Due date/);
    fireEvent.change(due, { target: { value: '2026-01-20' } });
    fireEvent.click(screen.getByTestId('timeline-editor-save'));
    await waitFor(() =>
      expect(captured.patchBody).toMatchObject({ due_date: '2026-01-20', version: 3 }),
    );

    fireEvent.click(screen.getByRole('tab', { name: 'Day' }));
    await waitFor(() => expect(screen.getByTestId('route-search')).toHaveTextContent('zoom=day'));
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
              is_archived: true,
              dependency_enforcement: 'warn',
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

  it('shows export options to members', async () => {
    stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByRole('button', { name: 'Import' })).toBeInTheDocument();
    fireEvent.pointerDown(await screen.findByRole('button', { name: 'Export' }), { button: 0 });
    const jsonLink = await screen.findByRole('menuitem', { name: 'Export JSON' });
    expect(jsonLink).toHaveAttribute('href', '/api/v1/projects/1/export?format=json');
    expect(screen.getByRole('menuitem', { name: 'Export CSV' })).toHaveAttribute(
      'href',
      '/api/v1/projects/1/export?format=csv',
    );
  });

  it('opens the import dialog with the caller writable workspaces', async () => {
    stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Import' }));

    expect(await screen.findByRole('heading', { name: 'Import project' })).toBeInTheDocument();
    expect(await screen.findByLabelText('Workspace')).toHaveValue('1');
    expect(await screen.findByRole('option', { name: 'Alpha Workspace' })).toBeInTheDocument();
  });

  it('hides export from project viewers but keeps workspace-scoped import', async () => {
    stubProjectPage({ role: 'viewer' });
    renderAt('/projects/1');
    expect(await screen.findByRole('heading', { name: 'Alpha Project' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Export' })).not.toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Import' })).toBeInTheDocument();
  });

  it('bulk update from the selection toolbar posts items with undo', async () => {
    const { captured } = stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    const boxes = await screen.findAllByRole('checkbox', { name: /^Select DSP-/ });
    fireEvent.click(boxes[0] as HTMLElement);
    fireEvent.click(boxes[1] as HTMLElement);
    expect(await screen.findByText('2 selected')).toBeInTheDocument();

    fireEvent.pointerDown(screen.getByRole('button', { name: /Status/ }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'In Progress' }));

    await waitFor(() => expect(captured.bulkBodies).toHaveLength(1));
    expect(captured.bulkBodies[0]).toMatchObject({
      operation: 'update',
      fields: { status_id: 20 },
      items: [{ task_id: 11 }, { task_id: 12 }],
    });
    const toastText = await screen.findByText('2 tasks updated.');
    const toastElement = toastText.closest('[data-sonner-toast]');
    expect(toastElement).not.toBeNull();
    fireEvent.click(within(toastElement as HTMLElement).getByRole('button', { name: 'Undo' }));

    await waitFor(() => expect(captured.bulkBodies).toHaveLength(2));
    expect(captured.bulkBodies[1]).toMatchObject({
      operation: 'update',
      items: [
        { task_id: 11, expected_version: 4, fields: { status_id: 10 } },
        { task_id: 12, expected_version: 4, fields: { status_id: 10 } },
      ],
    });
  });

  it('bulk partial failure names conflicts and keeps failed tasks selected', async () => {
    stubProjectPage({ bulkConflict: true });
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    const boxes = await screen.findAllByRole('checkbox', { name: /^Select DSP-/ });
    fireEvent.click(boxes[0] as HTMLElement);
    fireEvent.click(boxes[1] as HTMLElement);

    fireEvent.pointerDown(screen.getByRole('button', { name: /Priority/ }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'High' }));

    expect(
      await screen.findByText('1 of 2 tasks updated; 1 conflicted and 0 failed.'),
    ).toBeInTheDocument();
    expect(await screen.findByText('1 selected')).toBeInTheDocument();
  });

  it('selection mode has no serious axe violations', async () => {
    stubProjectPage();
    const { container } = renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    const boxes = await screen.findAllByRole('checkbox', { name: /^Select DSP-/ });
    fireEvent.click(boxes[0] as HTMLElement);
    expect(await screen.findByText('1 selected')).toBeInTheDocument();
    await expectNoSeriousAxeViolations(container);
  });

  it('list view multi-select feeds the bulk toolbar', async () => {
    stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'List' }));
    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    const boxes = await screen.findAllByRole('checkbox', { name: /^Select DSP-/ });
    fireEvent.click(boxes[0] as HTMLElement);
    fireEvent.click(boxes[1] as HTMLElement);
    expect(await screen.findByText('2 selected')).toBeInTheDocument();
  });

  it('duplicates the open task and offers to open the copy', async () => {
    const { captured } = stubProjectPage();
    renderAt('/projects/1?task=11');
    expect(await screen.findByLabelText('Title')).toHaveValue('Fix the thing');

    fireEvent.click(screen.getByRole('button', { name: 'Duplicate' }));
    await waitFor(() => expect(captured.duplicatedIds).toEqual([11]));
    const toastText = await screen.findByText('Task duplicated as DSP-77.');
    const toastElement = toastText.closest('[data-sonner-toast]');
    expect(toastElement).not.toBeNull();
    expect(
      within(toastElement as HTMLElement).getByRole('button', { name: 'Open' }),
    ).toBeInTheDocument();
  });

  it('deletes the open task after confirmation and offers undo', async () => {
    const { captured } = stubProjectPage();
    renderAt('/projects/1?task=11');
    expect(await screen.findByLabelText('Title')).toHaveValue('Fix the thing');

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Delete task' }));
    await waitFor(() => expect(captured.deletedIds).toEqual([11]));
    expect(await screen.findByText('Task DSP-1 deleted.')).toBeInTheDocument();

    const toastText = await screen.findByText('Task DSP-1 deleted.');
    const toastElement = toastText.closest('[data-sonner-toast]');
    expect(toastElement).not.toBeNull();
    fireEvent.click(within(toastElement as HTMLElement).getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(captured.restoredIds).toEqual([11]));
  });

  it('hides the selection toggle from project viewers', async () => {
    stubProjectPage({ role: 'viewer' });
    renderAt('/projects/1');
    expect(await screen.findByRole('heading', { name: 'Alpha Project' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Select' })).not.toBeInTheDocument();
  });

  it('drops board selections hidden by an active filter', async () => {
    stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    const boxes = await screen.findAllByRole('checkbox', { name: /^Select DSP-/ });
    fireEvent.click(boxes[0] as HTMLElement);
    expect(await screen.findByText('1 selected')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'In Progress' }));
    await waitFor(() => expect(screen.queryByText('1 selected')).not.toBeInTheDocument());
  });

  it('bulk delete confirms and offers restore undo', async () => {
    const { captured } = stubProjectPage();
    renderAt('/projects/1');
    expect(await screen.findByText('Fix the thing')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    const boxes = await screen.findAllByRole('checkbox', { name: /^Select DSP-/ });
    fireEvent.click(boxes[0] as HTMLElement);
    fireEvent.click(boxes[1] as HTMLElement);

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Delete tasks' }));

    await waitFor(() => expect(captured.bulkBodies).toHaveLength(1));
    expect(captured.bulkBodies[0]).toMatchObject({ operation: 'delete' });
    const toastText = await screen.findByText('2 tasks deleted.');
    const toastElement = toastText.closest('[data-sonner-toast]');
    expect(toastElement).not.toBeNull();
    fireEvent.click(within(toastElement as HTMLElement).getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(captured.bulkBodies).toHaveLength(2));
    expect(captured.bulkBodies[1]).toMatchObject({ operation: 'restore' });
  });

  it('hides import when the workspace role is viewer', async () => {
    stubProjectPage({ workspaceRole: 'viewer' });
    renderAt('/projects/1');
    expect(await screen.findByRole('heading', { name: 'Alpha Project' })).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Import' })).not.toBeInTheDocument(),
    );
  });
});

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient, type TaskDetailRead } from '../../api/hooks';
import { installFetchStub, setCsrfCookie } from '../../test/fetchStub';
import { TaskTimeTracking } from './TaskTimeTracking';

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const TODO = {
  id: 10,
  name: 'Todo',
  color: null,
  position_key: 'a',
  category: 'todo' as const,
  wip_limit: null,
  is_default: true,
};
const DETAIL: TaskDetailRead = {
  id: 42,
  key: 'DSP-42',
  task_number: 42,
  project_id: 1,
  workspace_id: 1,
  board_id: 7,
  parent_task_id: null,
  approval_state: 'not_required',
  approval_pending: false,
  approval_approver_ids: [],
  my_approval_decision: null,
  approval: {
    task_id: 42,
    state: 'not_required',
    policy: null,
    round: 0,
    requested_by: null,
    requested_at: null,
    decided_by: null,
    decided_at: null,
    decision_note: null,
    approvers: [],
    my_decision: null,
    can_decide: false,
    can_cancel: false,
    version: 1,
    history: [],
  },
  title: 'Task',
  description_json: null,
  description_text: '',
  priority: 'none',
  status: TODO,
  status_id: 10,
  assignee: null,
  assignee_id: null,
  assignees: [],
  creator_id: 1,
  due_date: null,
  start_date: null,
  estimate: 2,
  reminder_lead_minutes: null,
  completed_at: null,
  position_key: 'p1',
  version: 1,
  custom_fields: null,
  custom_field_values: [],
  is_milestone: false,
  is_blocked: false,
  blocked_by_count: 0,
  blocks_count: 0,
  subtask_total: 0,
  subtask_done: 0,
  subtasks: [],
  attachment_count: 0,
  time_tracked_seconds: 1800,
  tag_ids: [],
  tags: [],
  watcher_ids: [],
  watchers: [],
  relations: [],
  watching: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function entry(overrides: Record<string, unknown> = {}) {
  return {
    id: 9,
    workspace_id: 1,
    project_id: 1,
    task_id: 42,
    task_key: 'DSP-42',
    task_title: 'Task',
    user_id: 3,
    user_display_name: 'Member Time',
    work_date: '2026-03-02',
    description: 'Deep work',
    billable: true,
    started_at: null,
    ended_at: null,
    duration_seconds: 1800,
    is_running: false,
    version: 1,
    can_edit: true,
    created_at: '2026-03-02T00:00:00Z',
    updated_at: '2026-03-02T00:00:00Z',
    ...overrides,
  };
}

interface Calls {
  method: string;
  url: string;
  body: Record<string, unknown> | null;
}

function setup() {
  const calls: Calls[] = [];
  const state = {
    entries: [entry()],
    timerEntry: null as Record<string, unknown> | null,
    summary: {
      task_id: 42,
      total_seconds: 1800,
      entry_count: 1,
      my_total_seconds: 1800,
      my_entry_count: 1,
      running: false,
      estimate: 2,
      estimate_seconds: 7200,
    },
  };
  installFetchStub({
    '/auth/me': () => ({
      body: {
        id: 3,
        username: 'member',
        email: null,
        display_name: 'Member Time',
        is_instance_admin: false,
        is_disabled: false,
        has_password: true,
        last_login_at: null,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    }),
    '/tasks/42/time-summary': () => ({ body: state.summary }),
    '/tasks/42/time-entries': (init, url) => {
      const method = init.method ?? 'GET';
      const body =
        method === 'POST'
          ? (JSON.parse(String(init.body ?? '{}')) as Record<string, unknown>)
          : null;
      if (body !== null) calls.push({ method, url, body });
      else calls.push({ method, url, body: null });
      if (method === 'POST' && body !== null) {
        const created = entry({
          id: 10,
          work_date: String(body.work_date),
          duration_seconds: Number(body.duration_seconds),
          description: body.description ?? null,
          billable: body.billable !== false,
        });
        state.entries.push(created);
        const seconds = Number(body.duration_seconds);
        state.summary = {
          ...state.summary,
          total_seconds: state.summary.total_seconds + seconds,
          entry_count: state.summary.entry_count + 1,
          my_total_seconds: state.summary.my_total_seconds + seconds,
          my_entry_count: state.summary.my_entry_count + 1,
        };
        return { status: 201, body: created };
      }
      return { body: { items: state.entries } };
    },
    '/tasks/42/timer/start': (init, url) => {
      const body = JSON.parse(String(init.body ?? '{}')) as Record<string, unknown>;
      calls.push({ method: init.method ?? 'GET', url, body });
      const created = entry({
        id: 11,
        is_running: true,
        started_at: '2026-03-02T10:00:00Z',
        ended_at: null,
        duration_seconds: null,
        billable: body.billable !== false,
        description: null,
      });
      state.entries.push(created);
      state.timerEntry = created;
      state.summary = { ...state.summary, running: true };
      return { status: 201, body: created };
    },
    '/time-entries/9': (init, url) => {
      const body = JSON.parse(String(init.body ?? '{}')) as Record<string, unknown>;
      calls.push({ method: init.method ?? 'GET', url, body });
      const current = state.entries.find((item) => item.id === 9) ?? entry();
      const updated = {
        ...current,
        ...body,
        version: 2,
      };
      state.entries = state.entries.map((item) => (item.id === 9 ? updated : item));
      state.summary = {
        ...state.summary,
        total_seconds: Number(body.duration_seconds),
        my_total_seconds: Number(body.duration_seconds),
      };
      return { body: updated };
    },
    '/timer': () => ({ body: { entry: state.timerEntry } }),
  });
  return calls;
}

function renderPanel(readOnly = false) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <TaskTimeTracking detail={DETAIL} readOnly={readOnly} />
    </QueryClientProvider>,
  );
}

describe('TaskTimeTracking', () => {
  beforeEach(() => setCsrfCookie('test-csrf'));
  afterEach(() => vi.unstubAllGlobals());

  it('shows tracked total vs estimate and refreshes after logging a manual entry', async () => {
    const calls = setup();
    renderPanel();
    expect(await screen.findByText(/of 2h estimate/)).toBeInTheDocument();
    expect(screen.getAllByText('30m').length).toBeGreaterThan(0);
    expect(screen.getByRole('progressbar', { name: 'Tracked time vs estimate' })).toHaveAttribute(
      'aria-valuenow',
      '25',
    );
    expect(await screen.findByText('Deep work')).toBeInTheDocument();
    expect(screen.getAllByText('Billable').length).toBeGreaterThan(0);

    fireEvent.change(screen.getByLabelText('Work date'), { target: { value: '2026-03-02' } });
    fireEvent.change(screen.getByLabelText('Minutes'), { target: { value: '45' } });
    fireEvent.change(screen.getByLabelText('Note'), { target: { value: 'Review' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add entry' }));
    await waitFor(() => expect(calls.some((call) => call.method === 'POST')).toBe(true));
    const post = calls.find((call) => call.method === 'POST');
    expect(post?.body).toEqual({
      work_date: '2026-03-02',
      duration_seconds: 2700,
      billable: true,
      description: 'Review',
    });
    // Query invalidation refreshes the entries list and the summary/progress.
    expect(await screen.findByText('Review')).toBeInTheDocument();
    expect(screen.getByText('1h 15m')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: 'Tracked time vs estimate' })).toHaveAttribute(
      'aria-valuenow',
      '63',
    );
  });

  it('starts a timer and refreshes the entry list and running timer state', async () => {
    const calls = setup();
    renderPanel();
    await screen.findByText('Deep work');
    fireEvent.click(screen.getByRole('button', { name: 'Start timer' }));
    await waitFor(() => expect(calls.some((call) => call.url.includes('/timer/start'))).toBe(true));
    const startCall = calls.find((call) => call.url.includes('/timer/start'));
    expect(startCall?.method).toBe('POST');
    expect(startCall?.body).toEqual({ work_date: expect.any(String), billable: true });
    expect(await screen.findByRole('button', { name: 'Stop timer' })).toBeInTheDocument();
    expect((await screen.findAllByText('Running')).length).toBeGreaterThan(0);
  });

  it('edits a completed entry (duration, note, billable) through the versioned PATCH', async () => {
    const calls = setup();
    renderPanel();
    await screen.findByText('Deep work');
    fireEvent.click(screen.getByRole('button', { name: 'Edit time entry 9' }));
    const dialog = screen.getByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Minutes'), { target: { value: '15' } });
    fireEvent.change(within(dialog).getByLabelText('Note'), { target: { value: 'Updated note' } });
    fireEvent.click(within(dialog).getByRole('switch', { name: 'Billable' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save entry' }));
    await waitFor(() => expect(calls.some((call) => call.method === 'PATCH')).toBe(true));
    const patch = calls.find((call) => call.method === 'PATCH');
    expect(patch?.body).toEqual({
      work_date: '2026-03-02',
      duration_seconds: 900,
      description: 'Updated note',
      billable: false,
      version: 1,
    });
    expect(await screen.findByText('Updated note')).toBeInTheDocument();
    expect(screen.getByText('Non-billable')).toBeInTheDocument();
    expect(screen.getAllByText('15m').length).toBeGreaterThan(0);
  });

  it('hides write controls when read-only', async () => {
    setup();
    renderPanel(true);
    await screen.findByText('Deep work');
    expect(screen.queryByRole('button', { name: 'Start timer' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Minutes')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Delete time entry/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Edit time entry/ })).not.toBeInTheDocument();
  });
});

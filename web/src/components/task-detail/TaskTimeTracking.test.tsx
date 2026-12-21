import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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

const ENTRY = {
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
  started_at: null,
  ended_at: null,
  duration_seconds: 1800,
  is_running: false,
  version: 1,
  created_at: '2026-03-02T00:00:00Z',
  updated_at: '2026-03-02T00:00:00Z',
};

function setup() {
  const calls: { method: string; url: string; body: Record<string, unknown> | null }[] = [];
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
    '/projects/1/members': () => ({
      body: {
        items: [
          {
            user_id: 3,
            username: 'member',
            display_name: 'Member Time',
            role: 'member',
            created_at: '2026-01-01T00:00:00Z',
          },
        ],
      },
    }),
    '/tasks/42/time-entries': (init, url) => {
      const method = init.method ?? 'GET';
      calls.push({
        method,
        url,
        body:
          method === 'POST'
            ? (JSON.parse(String(init.body ?? '{}')) as Record<string, unknown>)
            : null,
      });
      if (method === 'POST') return { status: 201, body: { ...ENTRY, id: 10 } };
      return { body: { items: [ENTRY] } };
    },
    '/tasks/42/time-summary': () => ({
      body: {
        task_id: 42,
        total_seconds: 1800,
        entry_count: 1,
        my_total_seconds: 1800,
        my_entry_count: 1,
        running: false,
        estimate: 2,
        estimate_seconds: 7200,
      },
    }),
    '/tasks/42/timer/start': (init, url) => {
      calls.push({ method: init.method ?? 'GET', url, body: {} });
      return {
        status: 201,
        body: {
          ...ENTRY,
          id: 11,
          is_running: true,
          started_at: '2026-03-02T10:00:00Z',
          ended_at: null,
          duration_seconds: null,
        },
      };
    },
    '/timer': () => ({ body: { entry: null } }),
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

  it('shows tracked total vs estimate and logs a manual entry', async () => {
    const calls = setup();
    renderPanel();
    expect(await screen.findByText(/of 2h estimate/)).toBeInTheDocument();
    expect(screen.getAllByText('30m').length).toBeGreaterThan(0);
    expect(screen.getByRole('progressbar', { name: 'Tracked time vs estimate' })).toHaveAttribute(
      'aria-valuenow',
      '25',
    );
    expect(await screen.findByText('Deep work')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Work date'), { target: { value: '2026-03-02' } });
    fireEvent.change(screen.getByLabelText('Minutes'), { target: { value: '45' } });
    fireEvent.change(screen.getByLabelText('Note'), { target: { value: 'Review' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add entry' }));
    await waitFor(() => expect(calls.some((call) => call.method === 'POST')).toBe(true));
    const post = calls.find((call) => call.method === 'POST');
    expect(post?.body).toEqual({
      work_date: '2026-03-02',
      duration_seconds: 2700,
      description: 'Review',
    });
  });

  it('starts a timer and hides write controls for viewers', async () => {
    const calls = setup();
    renderPanel();
    await screen.findByText('Deep work');
    fireEvent.click(screen.getByRole('button', { name: 'Start timer' }));
    await waitFor(() =>
      expect(calls.some((call) => call.url.includes('/tasks/42/timer/start'))).toBe(true),
    );
    const startCall = calls.find((call) => call.url.includes('/tasks/42/timer/start'));
    expect(startCall?.method).toBe('POST');
  });

  it('hides write controls when read-only', async () => {
    setup();
    renderPanel(true);
    await screen.findByText('Deep work');
    expect(screen.queryByRole('button', { name: 'Start timer' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Minutes')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Delete time entry/ })).not.toBeInTheDocument();
  });
});

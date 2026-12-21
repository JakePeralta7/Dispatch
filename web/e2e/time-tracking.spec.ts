import { expectNoSeriousAxe } from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { expect, type Page, test } from '@playwright/test';

/**
 * Time tracking (EAB-101): task time panel (manual entry + totals vs estimate)
 * and the weekly timesheets page (submit + admin review), with axe checks.
 * Every API response is mocked via page.route (no backend needed).
 */

const ISO = '2026-01-01T00:00:00Z';
const adminUser = {
  id: 1,
  username: 'alice',
  email: 'alice@example.com',
  display_name: 'Alice Admin',
  is_instance_admin: true,
  is_disabled: false,
  has_password: true,
  last_login_at: null,
  created_at: ISO,
  updated_at: ISO,
};
const todoStatus = {
  id: 10,
  name: 'Todo',
  color: 'gray',
  position_key: 'a',
  category: 'todo',
  wip_limit: null,
  is_default: true,
};
const project = {
  id: 1,
  workspace_id: 1,
  name: 'Dispatch Ops',
  slug: 'dispatch-ops',
  key_prefix: 'DSP',
  description: null,
  is_archived: false,
  dependency_enforcement: 'warn',
  role: 'owner',
  created_at: ISO,
  updated_at: ISO,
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
const task = {
  id: 11,
  key: 'DSP-1',
  task_number: 1,
  project_id: 1,
  workspace_id: 1,
  board_id: 7,
  parent_task_id: null,
  title: 'Fix the thing',
  description_json: null,
  description_text: '',
  priority: 'high',
  status: todoStatus,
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
  version: 3,
  custom_fields: null,
  custom_field_values: [],
  is_milestone: false,
  is_blocked: false,
  blocked_by_count: 0,
  blocks_count: 0,
  reminder: null,
  blocked_by_task_ids: [],
  blocks_task_ids: [],
  subtask_total: 0,
  subtask_done: 0,
  attachment_count: 0,
  time_tracked_seconds: 1800,
  tag_ids: [],
  watching: false,
  created_at: ISO,
  updated_at: ISO,
};
const entry = {
  id: 9,
  workspace_id: 1,
  project_id: 1,
  task_id: 11,
  task_key: 'DSP-1',
  task_title: 'Fix the thing',
  user_id: 1,
  user_display_name: 'Alice Admin',
  work_date: '2026-03-02',
  description: 'Deep work',
  billable: true,
  started_at: null,
  ended_at: null,
  duration_seconds: 1800,
  is_running: false,
  version: 1,
  can_edit: true,
  created_at: ISO,
  updated_at: ISO,
};
const sheet = {
  workspace_id: 1,
  user_id: 1,
  user_display_name: 'Alice Admin',
  week_start: '2026-03-02',
  week_end: '2026-03-08',
  status: 'draft',
  version: 0,
  submitted_at: null,
  reviewed_by_id: null,
  reviewed_by_display_name: null,
  reviewed_at: null,
  review_note: null,
  total_seconds: 1800,
  entry_count: 1,
  entries: [entry],
  can_submit: true,
  can_withdraw: false,
  can_review: false,
  created_at: null,
  updated_at: null,
};
const teamSummary = {
  id: 4,
  workspace_id: 1,
  user_id: 2,
  user_display_name: 'Bob Member',
  week_start: '2026-03-02',
  week_end: '2026-03-08',
  status: 'submitted',
  version: 4,
  total_seconds: 5400,
  entry_count: 2,
  submitted_at: ISO,
  reviewed_by_id: null,
  reviewed_by_display_name: null,
  reviewed_at: null,
  review_note: null,
  created_at: ISO,
  updated_at: ISO,
};

interface State {
  createdEntry: Record<string, unknown> | null;
  submitBody: Record<string, unknown> | null;
  approveBody: Record<string, unknown> | null;
  mySheet: Record<string, unknown>;
  entries: Record<string, unknown>[];
  summary: Record<string, unknown>;
  timerEntry: Record<string, unknown> | null;
}

async function mockApi(page: Page): Promise<State> {
  const state: State = {
    createdEntry: null,
    submitBody: null,
    approveBody: null,
    mySheet: { ...sheet },
    entries: [{ ...entry }],
    summary: {
      task_id: 11,
      total_seconds: 1800,
      entry_count: 1,
      my_total_seconds: 1800,
      my_entry_count: 1,
      running: false,
      estimate: 2,
      estimate_seconds: 7200,
    },
    timerEntry: null,
  };
  await page.routeWebSocket(/\/ws(\?|$)/, (socket) => {
    socket.onMessage(() => {});
  });
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const method = route.request().method();
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/api/v1/setup/status') return json({ needs_admin: false, setup_completed: true });
    if (path === '/api/v1/auth/csrf') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        headers: { 'Set-Cookie': 'dispatch_csrf=e2e-csrf; Path=/' },
        body: JSON.stringify({ csrf_token: 'e2e-csrf' }),
      });
    }
    if (path === '/api/v1/auth/me') return json(adminUser);
    if (path === '/api/v1/auth/oidc/config') return json({ enabled: false });
    if (path === '/api/v1/ws/tickets') return json({ ticket: 'e2e-ticket', expires_in: 60 });
    if (path === '/api/v1/inbox/unread-count') return json({ unread: 0 });
    if (path === '/api/v1/projects') return json({ items: [project] });
    if (path === '/api/v1/projects/1') return json(project);
    if (path === '/api/v1/projects/1/boards') {
      return json({
        items: [
          {
            id: 7,
            project_id: 1,
            name: 'Board',
            is_default: true,
            created_at: ISO,
            updated_at: ISO,
          },
        ],
      });
    }
    if (path === '/api/v1/projects/1/boards/7/columns') {
      return json({
        board_id: 7,
        project_id: 1,
        columns: [{ status: todoStatus, wip_limit: null, task_count: 1, tasks: [task] }],
      });
    }
    if (path === '/api/v1/projects/1/tasks') return json({ items: [task] });
    if (path === '/api/v1/projects/1/members') {
      return json({
        items: [
          {
            user_id: 1,
            username: 'alice',
            display_name: 'Alice Admin',
            role: 'owner',
            created_at: ISO,
          },
        ],
      });
    }
    if (path === '/api/v1/saved-filters') return json({ items: [] });
    if (path === '/api/v1/activity') return json({ items: [] });
    if (path === '/api/v1/workspaces') return json({ items: [workspace] });
    if (path === '/api/v1/workspaces/1/members') return json({ items: [] });
    if (path === '/api/v1/tasks/11') {
      return json({
        ...task,
        subtasks: [],
        tags: [],
        watchers: [],
        watcher_ids: [],
        relations: [],
      });
    }
    if (path === '/api/v1/tasks/11/time-entries' && method === 'POST') {
      state.createdEntry = route.request().postDataJSON() as Record<string, unknown>;
      const created = { ...entry, id: 10, ...state.createdEntry };
      state.entries = [created, ...state.entries];
      const seconds = Number(state.createdEntry.duration_seconds);
      state.summary = {
        ...state.summary,
        total_seconds: Number(state.summary.total_seconds) + seconds,
        entry_count: Number(state.summary.entry_count) + 1,
        my_total_seconds: Number(state.summary.my_total_seconds) + seconds,
        my_entry_count: Number(state.summary.my_entry_count) + 1,
      };
      return json(created, 201);
    }
    if (path === '/api/v1/tasks/11/time-entries') return json({ items: state.entries });
    if (path === '/api/v1/tasks/11/time-summary') return json(state.summary);
    if (path === '/api/v1/timer') return json({ entry: state.timerEntry });
    if (/^\/api\/v1\/tasks\/\d+\/(comments|activity|attachments)$/.test(path)) {
      return json({ items: [] });
    }
    if (path === '/api/v1/workspaces/1/timesheets/1/2026-03-02/submit' && method === 'POST') {
      state.submitBody = route.request().postDataJSON() as Record<string, unknown>;
      state.mySheet = {
        ...sheet,
        status: 'submitted',
        version: 1,
        can_submit: false,
        can_withdraw: true,
      };
      return json(state.mySheet);
    }
    if (path === '/api/v1/workspaces/1/timesheets/2/2026-03-02/approve' && method === 'POST') {
      state.approveBody = route.request().postDataJSON() as Record<string, unknown>;
      return json({
        ...sheet,
        user_id: 2,
        user_display_name: 'Bob Member',
        status: 'approved',
        version: 5,
        can_submit: false,
        can_withdraw: false,
        can_review: false,
        reviewed_by_id: 1,
        reviewed_by_display_name: 'Alice Admin',
      });
    }
    if (path === '/api/v1/workspaces/1/timesheets/1/2026-03-02') return json(state.mySheet);
    if (path === '/api/v1/workspaces/1/timesheets/2/2026-03-02') {
      return json({
        ...sheet,
        user_id: 2,
        user_display_name: 'Bob Member',
        status: 'submitted',
        version: 4,
        can_submit: false,
        can_withdraw: false,
        can_review: true,
        entries: [{ ...entry, id: 12, user_id: 2, user_display_name: 'Bob Member' }],
      });
    }
    if (path === '/api/v1/workspaces/1/timesheets') return json({ items: [teamSummary] });
    return json({ code: 'not_found', detail: 'Not Found' }, 404);
  });
  return state;
}

let state: State;

test.beforeEach(async ({ page }) => {
  state = await mockApi(page);
});

test('task time panel logs a manual entry and shows total vs estimate', async ({ page }) => {
  await page.goto('/projects/1?task=11');
  await expect(page.getByRole('heading', { name: 'Time tracking' })).toBeVisible();
  await expect(page.getByText(/of 2h estimate/)).toBeVisible();
  await expect(page.getByRole('progressbar', { name: 'Tracked time vs estimate' })).toHaveAttribute(
    'aria-valuenow',
    '25',
  );
  await expect(page.getByText('Deep work')).toBeVisible();
  // Audit before the success toast appears (toasts are a separate surface).
  await expectNoSeriousAxe(page);
  await page.getByLabel('Work date').fill('2026-03-02');
  await page.getByLabel('Minutes', { exact: true }).fill('45');
  await page.getByLabel('Note').fill('Review');
  await page.getByRole('button', { name: 'Add entry' }).click();
  await expect
    .poll(() => state.createdEntry)
    .toEqual({
      work_date: '2026-03-02',
      duration_seconds: 2700,
      billable: true,
      description: 'Review',
    });
  // The panel refetches entries and totals after the mutation (M1).
  await expect(page.getByText('Review')).toBeVisible();
  await expect(page.getByText('1h 15m')).toBeVisible();
  await expect(page.getByRole('progressbar', { name: 'Tracked time vs estimate' })).toHaveAttribute(
    'aria-valuenow',
    '63',
  );
  await expect(page.getByText('Billable').first()).toBeVisible();
});

test('timesheet page submits and admin reviews another user', async ({ page }) => {
  await page.goto('/timesheets?workspace=1&week=2026-03-02');
  await expect(page.getByRole('heading', { name: 'Timesheets', exact: true })).toBeVisible();
  await expect(page.getByText('Deep work')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Team timesheets' })).toBeVisible();
  await expectNoSeriousAxe(page);
  await page.getByRole('button', { name: 'Submit week' }).click();
  await expect.poll(() => state.submitBody).toEqual({});
  await expect(page.getByRole('button', { name: 'Withdraw' })).toBeVisible();
  await page.getByRole('button', { name: 'View' }).click();
  await expect(page.getByRole('heading', { name: "Bob Member's timesheet" })).toBeVisible();
  await page.getByLabel('Review note (optional)').fill('Looks good');
  await page.getByRole('button', { name: 'Approve' }).click();
  await expect.poll(() => state.approveBody).toEqual({ version: 4, note: 'Looks good' });
});

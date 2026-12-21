import { expectNoSeriousAxe } from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { expect, type Page, test } from '@playwright/test';

/**
 * Workload & capacity planning end-to-end (EAB-100 / E20): the workspace
 * workload grid renders over-capacity highlighting, saves capacity settings
 * and reassigns a task through the versioned PATCH dialog; the project-scoped
 * route renders too. Every API response is mocked via page.route.
 */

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
const member = {
  user_id: 2,
  username: 'bob',
  display_name: 'Bob',
  role: 'member',
  created_at: ISO,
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

function workload(overrides: Record<string, unknown> = {}) {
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
    ...overrides,
  };
}

interface State {
  settingsPatch: Record<string, unknown> | null;
  taskPatch: Record<string, unknown> | null;
  capacityPuts: { url: string; body: Record<string, unknown> }[];
  capacityDeletes: string[];
  workloadUrls: string[];
}

async function mockApi(page: Page, options: { projectScope?: boolean } = {}): Promise<State> {
  const state: State = {
    settingsPatch: null,
    taskPatch: null,
    capacityPuts: [],
    capacityDeletes: [],
    workloadUrls: [],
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
    if (path === '/api/v1/auth/me') {
      return json({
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
      });
    }
    if (path === '/api/v1/auth/oidc/config') return json({ enabled: false });
    if (path === '/api/v1/ws/tickets') return json({ ticket: 'e2e-ticket', expires_in: 60 });
    if (path === '/api/v1/inbox/unread-count') return json({ unread: 0 });
    if (path === '/api/v1/workspaces') return json({ items: [workspace] });
    if (path === '/api/v1/projects') return json({ items: [project] });
    if (path === '/api/v1/workspaces/1/members') return json({ items: [member] });
    if (path === '/api/v1/projects/1/members') return json({ items: [member] });
    if (path === '/api/v1/projects/1') return json(project);
    if (path === '/api/v1/workspaces/1/workload/settings') {
      if (method === 'PATCH') {
        state.settingsPatch = route.request().postDataJSON() as Record<string, unknown>;
        return json({
          workspace_id: 1,
          estimate_unit: 'hours',
          default_weekly_capacity: 32,
          version: 3,
          updated_at: ISO,
        });
      }
      return json({
        workspace_id: 1,
        estimate_unit: 'points',
        default_weekly_capacity: 40,
        version: 2,
        updated_at: ISO,
      });
    }
    if (path === '/api/v1/workspaces/1/workload/capacities/2') {
      if (method === 'PUT') {
        state.capacityPuts.push({
          url: url.toString(),
          body: route.request().postDataJSON() as Record<string, unknown>,
        });
        return json({
          workspace_id: 1,
          user_id: 2,
          username: 'bob',
          display_name: 'Bob',
          weekly_capacity: 14,
          override_weekly_capacity: 14,
          is_override: true,
          version: 3,
          updated_at: ISO,
        });
      }
      if (method === 'DELETE') {
        state.capacityDeletes.push(url.toString());
        return route.fulfill({ status: 204, body: '' });
      }
    }
    if (path === '/api/v1/workspaces/1/workload/capacities') {
      return json({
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
      });
    }
    if (path === '/api/v1/workspaces/1/workload') {
      state.workloadUrls.push(url.toString());
      return json(workload());
    }
    if (path === '/api/v1/projects/1/workload') {
      state.workloadUrls.push(url.toString());
      return json(
        workload({
          scope: 'project',
          project_id: 1,
          can_manage: options.projectScope ?? false,
        }),
      );
    }
    if (path === '/api/v1/tasks/5' && method === 'PATCH') {
      state.taskPatch = route.request().postDataJSON() as Record<string, unknown>;
      return json({ ...task, assignee_ids: [1], version: 4 });
    }
    return json({ code: 'not_found', detail: 'Not Found' }, 404);
  });
  return state;
}

let state: State;

test.beforeEach(async ({ page }) => {
  state = await mockApi(page);
});

test('workspace workload renders, highlights capacity, saves settings and reassigns', async ({
  page,
}) => {
  await page.goto('/workload');
  await expect(page.getByRole('heading', { name: 'Workload & capacity' })).toBeVisible();
  const table = page.getByRole('table', { name: /Workload by assignee/ });
  await expect(table).toBeVisible();
  await expect(table.getByRole('rowheader', { name: /Bob/ })).toBeVisible();
  await expect(table.getByRole('rowheader', { name: /Unassigned/ })).toBeVisible();
  await expect(table.getByText('Over capacity').first()).toBeVisible();
  const pageOverflows = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1,
  );
  expect(pageOverflows).toBe(false);
  await expectNoSeriousAxe(page);

  await page.getByLabel('Estimate unit').selectOption('hours');
  await page.getByLabel('Default weekly capacity').fill('32');
  await page.getByRole('button', { name: 'Save settings' }).click();
  await expect.poll(() => state.settingsPatch).not.toBeNull();
  expect(state.settingsPatch).toEqual({
    estimate_unit: 'hours',
    default_weekly_capacity: 32,
    version: 2,
  });

  await page.getByRole('button', { name: /OPS-1.*reassign/ }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Assign to').selectOption('1');
  await dialog.getByRole('button', { name: 'Reassign task' }).click();
  await expect.poll(() => state.taskPatch).not.toBeNull();
  expect(state.taskPatch).toEqual({ assignees: [1], version: 3 });
});

test('capacity edit and clear send the versioned override writes', async ({ page }) => {
  await page.goto('/workload');
  await page.getByRole('button', { name: 'Edit capacity for Bob' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Weekly capacity').fill('14');
  await dialog.getByRole('button', { name: 'Save capacity' }).click();
  await expect.poll(() => state.capacityPuts.length).toBe(1);
  expect(state.capacityPuts[0].url).toContain('/workspaces/1/workload/capacities/2');
  expect(state.capacityPuts[0].body).toEqual({ weekly_capacity: 14, version: 2 });

  await page.getByRole('button', { name: 'Edit capacity for Bob' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Clear override' }).click();
  await expect.poll(() => state.capacityDeletes.length).toBe(1);
  expect(state.capacityDeletes[0]).toContain('version=2');
});

test('workload filters send project and granularity query params', async ({ page }) => {
  await page.goto('/workload');
  await expect(page.getByRole('table', { name: /Workload by assignee/ })).toBeVisible();
  await page.getByLabel('Project').selectOption('1');
  await expect
    .poll(() => state.workloadUrls.some((url) => url.includes('project_ids=1')))
    .toBe(true);
  await page.getByLabel('Buckets').selectOption('month');
  await expect
    .poll(() => state.workloadUrls.some((url) => url.includes('granularity=month')))
    .toBe(true);
});

test('project workload route renders scoped data and passes axe', async ({ page }) => {
  await page.goto('/projects/1/workload');
  await expect(page.getByRole('heading', { name: 'Ops workload' })).toBeVisible();
  await expect(page.getByRole('table', { name: /Workload by assignee/ })).toBeVisible();
  await expectNoSeriousAxe(page);
});

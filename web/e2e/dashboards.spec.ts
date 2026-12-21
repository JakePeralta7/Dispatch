import { expectNoSeriousAxe } from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { expect, type Page, test } from '@playwright/test';

/**
 * Dashboards end-to-end (EAB-96): the saved-dashboard page renders aggregate
 * widgets, applies a filter through the versioned PATCH and passes axe; the
 * project dashboard renders the built-in report. Every API response is mocked
 * via page.route, so the run needs no backend (same convention as the other
 * responsive specs).
 */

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
const dashboard = {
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
};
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
const project = {
  id: 1,
  workspace_id: 1,
  name: 'Dispatch Ops',
  slug: 'dispatch-ops',
  key_prefix: 'DSP',
  description: null,
  is_archived: false,
  dependency_enforcement: 'warn',
  role: 'member',
  created_at: ISO,
  updated_at: ISO,
};

function reportData(widgets: unknown[], name: string, dashboardId: number | null) {
  return {
    dashboard_id: dashboardId,
    name,
    workspace_id: 1,
    project_ids: [1],
    filters,
    widgets,
    generated_at: ISO,
  };
}

interface State {
  patchBody: Record<string, unknown> | null;
}

async function mockApi(page: Page): Promise<State> {
  const state: State = { patchBody: null };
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
    if (path === '/api/v1/dashboards/5/data') {
      return json(reportData([widgetData], 'Sprint report', 5));
    }
    if (path === '/api/v1/dashboards/5' && method === 'PATCH') {
      state.patchBody = route.request().postDataJSON() as Record<string, unknown>;
      return json({ ...dashboard, version: 2 });
    }
    if (path === '/api/v1/dashboards/5') return json(dashboard);
    if (path === '/api/v1/workspaces/1/members') return json({ items: [] });
    if (path === '/api/v1/workspaces/1/dashboards') return json({ items: [dashboard] });
    if (path === '/api/v1/workspaces') {
      return json({
        items: [
          {
            id: 1,
            name: 'Acme',
            slug: 'acme',
            description: null,
            role: 'owner',
            created_at: ISO,
            updated_at: ISO,
          },
        ],
      });
    }
    if (path === '/api/v1/projects') return json({ items: [project] });
    if (path === '/api/v1/projects/1/dashboard') {
      return json(
        reportData(
          [
            widgetData,
            {
              ...widgetData,
              widget_id: null,
              kind: 'workload',
              title: 'Workload by assignee',
              buckets: [],
              workload: [],
            },
          ],
          'Dispatch Ops dashboard',
          null,
        ),
      );
    }
    if (path === '/api/v1/projects/1') return json(project);
    return json({ code: 'not_found', detail: 'Not Found' }, 404);
  });
  return state;
}

let state: State;

test.beforeEach(async ({ page }) => {
  state = await mockApi(page);
});

test('saved dashboard renders widgets, applies filters and passes axe', async ({ page }) => {
  await page.goto('/dashboards/5');
  await expect(page.getByRole('heading', { name: 'Sprint report' })).toBeVisible();
  await expect(page.getByRole('table', { name: /Tasks by status/ })).toBeVisible();
  await expect(page.getByRole('rowheader', { name: 'Todo' })).toBeVisible();
  await expectNoSeriousAxe(page);

  await page.getByLabel('From').fill('2026-01-01');
  await page.getByRole('button', { name: 'Apply filters' }).click();
  await expect.poll(() => state.patchBody).not.toBeNull();
  // The filter PATCH carries the dashboard version (concurrent edits 409).
  expect(state.patchBody).toMatchObject({ filters: { date_from: '2026-01-01' }, version: 1 });
});

test('dashboard index lists saved reports and passes axe', async ({ page }) => {
  await page.goto('/dashboards');
  await expect(page.getByRole('heading', { name: 'Dashboards' })).toBeVisible();
  await expect(page.getByRole('link', { name: /Sprint report/ })).toBeVisible();
  await expectNoSeriousAxe(page);
});

test('project dashboard renders the built-in report and passes axe', async ({ page }) => {
  await page.goto('/projects/1/dashboard');
  await expect(page.getByRole('heading', { name: 'Dispatch Ops dashboard' })).toBeVisible();
  await expect(page.getByText('Workload by assignee')).toBeVisible();
  await expectNoSeriousAxe(page);
});

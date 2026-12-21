import { expectNoSeriousAxe } from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { expect, type Page, test } from '@playwright/test';

/**
 * Strategy layer end-to-end (EAB-102): goals/OKRs with linked rollups,
 * portfolios with health rollups and the strategy map. Every API response is
 * mocked via page.route, so the run needs no backend; each viewport also runs
 * the shared axe smoke check.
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
const rollupProject = {
  id: 1,
  name: 'Dispatch Ops',
  slug: 'dispatch-ops',
  key_prefix: 'DSP',
  is_archived: false,
  task_count: 4,
  completed_tasks: 3,
  open_tasks: 1,
  overdue_tasks: 0,
  completion_percent: 75,
  health: 'on_track',
};
const objective = {
  id: 5,
  workspace_id: 1,
  title: 'Retention',
  description: 'Keep customers engaged',
  kind: 'objective',
  parent_goal_id: null,
  owner_id: 1,
  owner_display_name: 'Alice Admin',
  status: 'on_track',
  progress_mode: 'projects',
  progress: 75,
  progress_total: 4,
  progress_completed: 3,
  linked_project_count: 1,
  linked_task_count: 0,
  can_write: true,
  version: 1,
  created_at: ISO,
  updated_at: ISO,
};
const keyResult = {
  ...objective,
  id: 6,
  title: 'NRR 110%',
  description: null,
  kind: 'key_result',
  parent_goal_id: 5,
  progress_mode: 'manual',
  progress: 60,
  progress_total: 0,
  progress_completed: 0,
  linked_project_count: 0,
};
const goalDetail = {
  ...objective,
  linked_projects: [rollupProject],
  linked_tasks: [
    {
      id: 9,
      key: 'DSP-9',
      title: 'Ship onboarding',
      project_id: 1,
      project_name: 'Dispatch Ops',
      status_name: 'In Progress',
      completed: false,
      due_date: null,
    },
  ],
};
const portfolio = {
  id: 4,
  workspace_id: 1,
  name: 'Core',
  description: 'Top bets',
  owner_id: 1,
  owner_display_name: 'Alice Admin',
  health: 'on_track',
  project_count: 1,
  task_count: 4,
  completed_tasks: 3,
  open_tasks: 1,
  overdue_tasks: 0,
  completion_percent: 75,
  can_write: true,
  version: 1,
  created_at: ISO,
  updated_at: ISO,
};
const portfolioDetail = { ...portfolio, projects: [rollupProject] };

interface MockState {
  patchBodies: Record<string, unknown>[];
  postBodies: Record<string, unknown>[];
  deletes: string[];
  unlinks: string[];
  goalDetail: typeof goalDetail;
}

async function mockApi(page: Page): Promise<MockState> {
  const state: MockState = {
    patchBodies: [],
    postBodies: [],
    deletes: [],
    unlinks: [],
    goalDetail: { ...goalDetail },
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
    const noContent = () => route.fulfill({ status: 204 });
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
    if (path === '/api/v1/workspaces/1/members') return json({ items: [] });
    if (path === '/api/v1/workspaces/1/goals' && method === 'POST') {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      state.postBodies.push(body);
      return json({ ...goalDetail, id: 8, title: String(body.title) }, 201);
    }
    if (path === '/api/v1/goals/5/projects/1' && method === 'DELETE') {
      state.unlinks.push('project:1');
      return noContent();
    }
    if (path === '/api/v1/goals/5' && method === 'PATCH') {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      state.patchBodies.push(body);
      state.goalDetail = {
        ...state.goalDetail,
        ...(typeof body.title === 'string' ? { title: body.title } : {}),
        ...(typeof body.status === 'string' ? { status: body.status } : {}),
        ...(typeof body.progress_mode === 'string' ? { progress_mode: body.progress_mode } : {}),
        version: state.goalDetail.version + 1,
      };
      return json(state.goalDetail);
    }
    if (path === '/api/v1/goals/5' && method === 'DELETE') {
      state.deletes.push('5');
      return noContent();
    }
    if (path === '/api/v1/goals/5') return json(state.goalDetail);
    if (path === '/api/v1/workspaces/1/goals') return json({ items: [objective, keyResult] });
    if (path === '/api/v1/portfolios/4') return json(portfolioDetail);
    if (path === '/api/v1/workspaces/1/portfolios') return json({ items: [portfolio] });
    if (path === '/api/v1/workspaces/1/strategy-map') {
      return json({
        workspace_id: 1,
        goals: [objective, keyResult],
        portfolios: [portfolio],
        generated_at: ISO,
      });
    }
    if (path === '/api/v1/projects/1/tasks') return json({ items: [] });
    return json({ code: 'not_found', detail: 'Not Found' }, 404);
  });
  return state;
}

let state: MockState;

test.beforeEach(async ({ page }) => {
  state = await mockApi(page);
});

test('goals page lists objectives/key results and opens linked details with axe', async ({
  page,
}) => {
  await page.goto('/goals');
  await expect(page.getByRole('heading', { name: 'Goals & OKRs' })).toBeVisible();
  await expect(page.getByText('Retention', { exact: true })).toBeVisible();
  await expect(page.getByText('NRR 110%', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Details for Retention' }).click();
  await expect(page.getByText('Ship onboarding', { exact: true })).toBeVisible();
  await expect(page.getByText('Dispatch Ops', { exact: true }).first()).toBeVisible();
  await expectNoSeriousAxe(page);
});

test('portfolios page shows health rollups and project rows with axe', async ({ page }) => {
  await page.goto('/portfolios');
  await expect(page.getByRole('heading', { name: 'Portfolios' })).toBeVisible();
  await expect(page.getByText('Core', { exact: true }).first()).toBeVisible();
  await page.getByRole('button', { name: 'Details for Core' }).click();
  await expect(page.getByText('Dispatch Ops', { exact: true }).first()).toBeVisible();
  await expect(page.getByText('On track').first()).toBeVisible();
  await expectNoSeriousAxe(page);
});

test('strategy map links objectives, key results and portfolio health with axe', async ({
  page,
}) => {
  await page.goto('/strategy');
  await expect(page.getByRole('heading', { name: 'Strategy map' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Objectives & key results' })).toBeVisible();
  await expect(page.getByText('Retention', { exact: true })).toBeVisible();
  await expect(page.getByText('NRR 110%', { exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Portfolio health' })).toBeVisible();
  await expect(page.getByText('Core', { exact: true }).first()).toBeVisible();
  await expectNoSeriousAxe(page);
});

test('goal create/edit/link-unlink/delete mutation workflow passes axe', async ({ page }) => {
  await page.goto('/goals');
  await page.getByRole('button', { name: 'Details for Retention' }).click();
  await expect(page.getByText('Ship onboarding', { exact: true })).toBeVisible();

  await page.getByRole('button', { name: /Edit goal/ }).click();
  const editDialog = page.getByRole('dialog');
  await expect(editDialog).toBeVisible();
  await expectNoSeriousAxe(page);
  await editDialog.getByLabel('Title').fill('Retention updated');
  await editDialog.getByRole('button', { name: 'Save goal' }).click();
  await expect.poll(() => state.patchBodies.length).toBe(1);
  expect(state.patchBodies[0]).toMatchObject({
    title: 'Retention updated',
    progress_mode: 'projects',
    version: 1,
  });
  expect(state.patchBodies[0]).not.toHaveProperty('progress');
  await expect(page.getByRole('heading', { name: 'Retention updated' })).toBeVisible();

  await page.getByRole('button', { name: 'Unlink project Dispatch Ops' }).click();
  await expect.poll(() => state.unlinks.length).toBe(1);
  // Let the success toasts clear (the shared toaster contrast is unrelated to
  // this dialog) before running axe on the confirm dialog.
  await expect(page.locator('[data-sonner-toast]')).toHaveCount(0, { timeout: 8000 });

  await page.getByRole('button', { name: /Delete goal/ }).click();
  const confirmDialog = page.getByRole('dialog');
  await expect(confirmDialog).toBeVisible();
  await expectNoSeriousAxe(page);
  await confirmDialog.getByRole('button', { name: 'Delete goal' }).click();
  await expect.poll(() => state.deletes.length).toBe(1);
});

test('creates a goal through the dialog and posts the expected payload', async ({ page }) => {
  await page.goto('/goals');
  await page.getByRole('button', { name: /New goal/ }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await dialog.getByLabel('Title').fill('Expansion');
  await expectNoSeriousAxe(page);
  await dialog.getByRole('button', { name: 'Create goal' }).click();
  await expect.poll(() => state.postBodies.length).toBe(1);
  expect(state.postBodies[0]).toMatchObject({
    title: 'Expansion',
    kind: 'objective',
    progress_mode: 'manual',
    progress: 0,
  });
});

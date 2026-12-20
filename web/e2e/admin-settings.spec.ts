import {
  expectMinTouchTarget,
  expectNoSeriousAxe,
  screenshot,
} from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { expect, type Page, test } from '@playwright/test';

/**
 * E01 admin surfaces: workspace and project settings at every configured
 * viewport. API responses are mocked via page.route (no backend needed);
 * the 320px project checks reflow, horizontal scroll, touch targets and
 * axe, matching the responsive-320 conventions.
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

const workspace = {
  id: 1,
  name: 'Acme',
  slug: 'acme',
  description: 'Main workspace',
  role: 'owner',
  created_at: ISO,
  updated_at: ISO,
};

const workspaceMembers = [
  {
    user_id: 9,
    username: 'alice',
    display_name: 'Alice Lee',
    role: 'owner',
    created_at: ISO,
  },
  {
    user_id: 11,
    username: 'bob',
    display_name: 'Bob Ray',
    role: 'member',
    created_at: ISO,
  },
];

const project = {
  id: 1,
  workspace_id: 1,
  name: 'Dispatch Ops',
  slug: 'dispatch-ops',
  key_prefix: 'DSP',
  description: 'Ops work',
  is_archived: false,
  role: 'owner',
  created_at: ISO,
  updated_at: ISO,
};

const statuses = [
  {
    id: 10,
    project_id: 1,
    name: 'Todo',
    color: 'gray',
    position_key: 'a',
    category: 'todo',
    wip_limit: null,
    is_default: true,
    created_at: ISO,
    updated_at: ISO,
  },
  {
    id: 20,
    project_id: 1,
    name: 'Doing',
    color: 'blue',
    position_key: 'b',
    category: 'in_progress',
    wip_limit: 3,
    is_default: false,
    created_at: ISO,
    updated_at: ISO,
  },
  {
    id: 30,
    project_id: 1,
    name: 'Done',
    color: 'green',
    position_key: 'c',
    category: 'done',
    wip_limit: null,
    is_default: false,
    created_at: ISO,
    updated_at: ISO,
  },
];

const boards = [
  {
    id: 7,
    project_id: 1,
    name: 'Board',
    is_default: true,
    created_at: ISO,
    updated_at: ISO,
  },
];

const projectMembers = [
  {
    user_id: 9,
    username: 'alice',
    display_name: 'Alice Lee',
    role: 'owner',
    created_at: ISO,
  },
];

async function mockApi(page: Page) {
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
        headers: { 'Set-Cookie': 'dispatch_csrf=pw-csrf; Path=/' },
        body: JSON.stringify({ csrf_token: 'pw-csrf' }),
      });
    }
    if (path === '/api/v1/auth/me') return json(adminUser);
    if (path === '/api/v1/workspaces/1/members') return json({ items: workspaceMembers });
    if (path === '/api/v1/workspaces/1' && method === 'PATCH') {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      return json({ ...workspace, ...body });
    }
    if (path === '/api/v1/workspaces/1') return json(workspace);
    if (path === '/api/v1/workspaces') return json({ items: [workspace] });
    if (path === '/api/v1/projects/1/statuses') return json({ items: statuses });
    if (path === '/api/v1/projects/1/boards') return json({ items: boards });
    if (path === '/api/v1/projects/1/members') return json({ items: projectMembers });
    if (path === '/api/v1/projects/1') return json(project);
    if (path === '/api/v1/projects') return json({ items: [project] });
    return json({ code: 'not_found', message: 'Not Found' }, 404);
  });
}

async function expectNoPageHorizontalScroll(page: Page) {
  const metrics = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(
    metrics.scrollWidth,
    `scrollWidth ${metrics.scrollWidth} <= innerWidth ${metrics.innerWidth}`,
  ).toBeLessThanOrEqual(metrics.innerWidth);
}

test.beforeEach(async ({ page }) => {
  await mockApi(page);
});

test('workspace settings: rename round-trip, member roles, 320 reflow', async ({
  page,
}, testInfo) => {
  const is320 = testInfo.project.name === 'chromium-mobile-320';
  await page.goto('/workspaces/1/settings');
  await expect(page.getByRole('heading', { name: 'Acme settings' })).toBeVisible();
  await expect(page.getByText('Alice Lee').filter({ visible: true }).first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Add member' })).toBeVisible();
  await expectMinTouchTarget(page.getByRole('button', { name: 'Add member' }), {
    label: 'Add member button',
  });

  await page.getByRole('button', { name: 'Add member' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel('User ID')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();

  await expectNoPageHorizontalScroll(page);
  // Run axe before the rename toast appears: the shared toast surface is not
  // part of this page and its contrast is covered by the ui-components suite.
  if (is320) await expectNoSeriousAxe(page);

  await page.getByLabel('Name').fill('Acme Renamed');
  const patch = page.waitForRequest(
    (request) => request.method() === 'PATCH' && request.url().endsWith('/api/v1/workspaces/1'),
  );
  await page.getByRole('button', { name: 'Save workspace' }).click();
  expect((await patch).postDataJSON()).toMatchObject({ name: 'Acme Renamed' });

  if (is320) await screenshot(page, 'workspace-settings-320');
});

test('project settings: sections, status dialog, typed delete, 320 reflow', async ({
  page,
}, testInfo) => {
  const is320 = testInfo.project.name === 'chromium-mobile-320';
  await page.goto('/projects/1/settings');
  await expect(page.getByRole('heading', { name: 'Dispatch Ops settings' })).toBeVisible();
  await expect(page.getByRole('list', { name: 'Statuses' })).toBeVisible();
  await expect(page.getByRole('list', { name: 'Boards' })).toBeVisible();
  await expect(page.getByText('Alice Lee').filter({ visible: true }).first()).toBeVisible();

  await page.getByRole('button', { name: 'Edit Todo' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toBeHidden();

  await page.getByRole('button', { name: 'Delete project' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  const confirm = dialog.getByRole('button', { name: 'Delete project' });
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel('Type "Dispatch Ops" to confirm').fill('Dispatch Ops');
  await expect(confirm).toBeEnabled();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();

  await expectNoPageHorizontalScroll(page);
  if (is320) {
    await screenshot(page, 'project-settings-320');
    await expectNoSeriousAxe(page);
  }
});

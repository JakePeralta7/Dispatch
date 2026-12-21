import { expectNoSeriousAxe } from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { expect, test } from '@playwright/test';

/**
 * Approvals (EAB-103): the workspace/My Approvals list renders and is
 * accessible. Every API response is mocked, so the run needs no backend.
 */

const adminUser = {
  id: 1,
  username: 'alice',
  email: 'alice@example.com',
  display_name: 'Alice Admin',
  is_instance_admin: true,
  is_disabled: false,
  has_password: true,
  last_login_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const project = {
  id: 1,
  workspace_id: 1,
  name: 'Dispatch Ops',
  key_prefix: 'DSP',
  role: 'member',
  is_archived: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const approval = {
  task_id: 9,
  task_key: 'DSP-9',
  task_title: 'Ship the approval flow',
  project_id: 1,
  project_name: 'Dispatch Ops',
  project_key: 'DSP',
  workspace_id: 1,
  state: 'pending',
  policy: 'all',
  round: 1,
  requested_by: { id: 2, username: 'bob', display_name: 'Bob Requester' },
  requested_at: '2026-01-01T00:00:00Z',
  decided_at: null,
  due_date: null,
  priority: 'high',
  approvers: [
    {
      user: { id: 1, username: 'alice', display_name: 'Alice Admin' },
      decision: 'pending',
      decided_at: null,
      decision_note: null,
    },
  ],
  my_decision: 'pending',
  version: 4,
};

test.beforeEach(async ({ page }) => {
  await page.routeWebSocket(/\/ws(\?|$)/, (socket) => {
    socket.onMessage(() => {});
  });
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/api/v1/setup/status') {
      return json({ needs_admin: false, setup_completed: true });
    }
    if (path === '/api/v1/auth/csrf') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        headers: { 'Set-Cookie': 'dispatch_csrf=pw-csrf; Path=/' },
        body: JSON.stringify({ csrf_token: 'pw-csrf' }),
      });
    }
    if (path === '/api/v1/auth/me') return json(adminUser);
    if (path === '/api/v1/auth/oidc/config') return json({ enabled: false });
    if (path === '/api/v1/ws/tickets') return json({ ticket: 'pw-ticket', expires_in: 60 });
    if (path === '/api/v1/projects') return json({ items: [project] });
    if (path === '/api/v1/inbox/unread-count') return json({ unread: 0 });
    if (path === '/api/v1/approvals') return json({ items: [approval] });
    if (path === '/api/v1/notification-preferences') {
      return json({
        in_app_enabled: true,
        email_enabled: true,
        digest_cadence: 'daily',
        digest_hour: 8,
        timezone: 'UTC',
        version: 1,
      });
    }
    return json({ code: 'not_found', message: 'Not Found' }, 404);
  });
});

test('approvals list renders and passes axe', async ({ page }) => {
  await page.goto('/approvals');
  await expect(page.getByRole('heading', { name: 'Approvals' })).toBeVisible();
  await expect(page.getByRole('link', { name: /DSP-9/ })).toBeVisible();
  await expect(page.getByText('Dispatch Ops (DSP)')).toBeVisible();
  await expectNoSeriousAxe(page);
});

test('my approvals toggle narrows the list request', async ({ page }) => {
  const requested: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('/api/v1/approvals')) requested.push(request.url());
  });
  await page.goto('/approvals');
  await page.getByRole('button', { name: 'My approvals' }).click();
  await expect.poll(() => requested.some((url) => url.includes('approver_id=me'))).toBe(true);
});

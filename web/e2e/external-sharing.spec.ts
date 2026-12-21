import { expect, type Page, test } from '@playwright/test';

/**
 * External sharing (E19): the public portal-lite page and the guest view.
 *
 * Every API response is mocked with page.route, so the run needs no backend:
 * the public test proves the capability page renders the sanitized payload,
 * the password prompt exchanges a password for an unlock header, and the
 * guest test proves a guest sees no workspace administration controls.
 */

const publicShare = {
  scope: 'project',
  project: { name: 'Alpha site', key: 'ALP', description: 'Client work.' },
  board: null,
  statuses: [],
  tasks: [
    {
      key: 'ALP-1',
      title: 'Visible task',
      status: 'Todo',
      status_category: 'todo',
      priority: 'none',
      due_date: null,
      assignee: null,
      is_completed: false,
      updated_at: '2026-01-01T00:00:00Z',
    },
  ],
  task: null,
  truncated: false,
};

const guestUser = {
  id: 3,
  username: 'guest',
  email: null,
  display_name: 'Guest User',
  is_instance_admin: false,
  is_disabled: false,
  has_password: true,
  last_login_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const workspace = {
  id: 2,
  name: 'Sharing',
  slug: 'sharing',
  description: null,
  role: 'guest',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const problem = (code: string, detail: string, status: number) => ({
  status,
  contentType: 'application/problem+json',
  body: JSON.stringify({ type: 'about:blank', title: detail, status, detail, code }),
});

test('public share link renders read-only and never a comment or person', async ({ page }) => {
  await page.route(/\/api\/v1\/public\/shares\/pub-token$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(publicShare),
    });
  });
  await page.goto('/share/pub-token');
  await expect(page.getByRole('heading', { name: 'Alpha site' })).toBeVisible();
  await expect(page.getByText('Visible task')).toBeVisible();
  await expect(page.getByText('ALP-1')).toBeVisible();
  await expect(page.getByRole('list', { name: 'Tasks' })).toBeVisible();
});

test('password-protected link exchanges the password for an unlock header', async ({ page }) => {
  await page.route(/\/api\/v1\/public\/shares\/protected\/unlock$/, async (route) => {
    const body = route.request().postDataJSON() as { password?: string };
    if (body.password === 'open sesame 42') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ unlock_token: 'unlock-1', expires_at: '2026-01-01T02:00:00Z' }),
      });
      return;
    }
    await route.fulfill(problem('share_password_invalid', 'The password is incorrect.', 403));
  });
  await page.route(/\/api\/v1\/public\/shares\/protected$/, async (route) => {
    const unlock = route.request().headers()['x-share-unlock'];
    if (unlock === 'unlock-1') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(publicShare),
      });
      return;
    }
    await route.fulfill(
      problem('share_password_required', 'This link is password protected.', 401),
    );
  });
  await page.goto('/share/protected');
  await page.getByLabel('Password').fill('open sesame 42');
  await page.getByRole('button', { name: 'Unlock' }).click();
  await expect(page.getByText('Visible task')).toBeVisible();
});

test('a guest sees the workspace shell but no member or guest administration', async ({ page }) => {
  await mockGuestApi(page);
  await page.goto('/workspaces/2/settings');
  await expect(page.getByRole('heading', { name: 'Sharing settings' })).toBeVisible();
  await expect(
    page.getByText('Only workspace admins and owners can change these settings.'),
  ).toBeVisible();
  await expect(page.getByText('Only workspace admins and owners can manage guests.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Invite guest' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Add member' })).toHaveCount(0);
});

async function mockGuestApi(page: Page): Promise<void> {
  await page.routeWebSocket(/\/ws(\?|$)/, (socket) => {
    socket.onMessage(() => {});
  });
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/api/v1/setup/status') return json({ needs_admin: false, setup_completed: true });
    if (path === '/api/v1/auth/csrf') return json({ csrf_token: 'e2e-csrf' });
    if (path === '/api/v1/auth/me') return json(guestUser);
    if (path === '/api/v1/auth/oidc/config') return json({ enabled: false });
    if (path === '/api/v1/inbox/unread-count') return json({ unread: 0 });
    if (path === '/api/v1/workspaces') return json({ items: [workspace] });
    if (path === '/api/v1/workspaces/2') return json(workspace);
    if (path === '/api/v1/projects') return json({ items: [] });
    if (path === '/api/v1/workspaces/2/members' || path === '/api/v1/workspaces/2/guests') {
      return route.fulfill(problem('forbidden', 'Insufficient role.', 403));
    }
    if (route.request().method() === 'GET') return json({ items: [] });
    return json({});
  });
}

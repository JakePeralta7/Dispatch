import { expect, type Page, test } from '@playwright/test';

/**
 * Forms/intake (EAB-92): the public capability page end to end and the
 * project builder. Every API response is mocked with page.route, so the run
 * needs no backend; the public submission asserts the multipart request
 * actually reaches the CSRF-exempt route.
 */

const user = {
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
  workspace_id: 2,
  name: 'Requests',
  slug: 'requests',
  key_prefix: 'REQ',
  description: null,
  is_archived: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  role: 'owner',
};

const publicForm = {
  name: 'Bug intake',
  description: 'Tell us what broke.',
  confirmation_message: 'Got it!',
  fields: [
    {
      id: 1,
      kind: 'title',
      label: 'Title',
      help_text: 'Short summary',
      is_required: true,
      field_type: null,
      options: [],
    },
    {
      id: 2,
      kind: 'custom_field',
      label: 'Severity',
      help_text: null,
      is_required: false,
      field_type: 'single_select',
      options: [
        { id: 'low', label: 'Low', color: null },
        { id: 'high', label: 'High', color: null },
      ],
    },
  ],
};

const form = {
  id: 5,
  project_id: 1,
  name: 'Bug intake',
  description: null,
  is_active: true,
  has_public_token: true,
  public_token_prefix: 'abcd1234',
  token_created_at: '2026-01-01T00:00:00Z',
  expires_at: null,
  submission_limit: null,
  submission_count: 1,
  confirmation_message: 'Got it!',
  redirect_url: null,
  default_title: null,
  default_description: null,
  default_priority: 'none',
  default_assignee_id: null,
  default_tag_ids: [],
  default_due_days: null,
  fields: [
    {
      id: 10,
      kind: 'title',
      custom_field_id: null,
      label: 'Title',
      help_text: null,
      is_required: true,
      position_key: 'a0',
      field_type: null,
      options: [],
    },
  ],
  created_by_id: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

test('public form submits without a session', async ({ page }) => {
  let submitted = false;
  await page.route(/\/api\/v1\/public\/forms\/pub-token(\/submissions)?$/, async (route) => {
    if (route.request().method() === 'POST') {
      submitted = true;
      await route.fulfill({
        status: 201,
        contentType: 'application/json',
        body: JSON.stringify({
          submitted: true,
          confirmation_message: 'Got it!',
          redirect_url: null,
        }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(publicForm),
    });
  });

  await page.goto('/forms/pub-token');
  await expect(page.getByRole('heading', { name: 'Bug intake' })).toBeVisible();
  await expect(page.getByText('Tell us what broke.')).toBeVisible();
  await page.getByLabel(/Title/).fill('Export is broken');
  await page.getByLabel('Severity').selectOption('high');
  await page.getByRole('button', { name: 'Submit' }).click();
  await expect(page.getByText('Got it!')).toBeVisible();
  expect(submitted).toBe(true);
});

test('builder lists forms and shows the one-time token after regeneration', async ({ page }) => {
  await mockAuthenticatedApi(page);
  await page.goto('/projects/1/forms');
  await expect(page.getByRole('heading', { name: 'Requests forms' })).toBeVisible();
  await expect(page.getByLabel('Name')).toHaveValue('Bug intake');

  await page.getByRole('button', { name: /Regenerate/ }).click();
  await expect(page.getByLabel('Public form link')).toHaveValue(/brand-new-token/);
});

async function mockAuthenticatedApi(page: Page): Promise<void> {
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
    if (path === '/api/v1/auth/csrf') return json({ csrf_token: 'e2e-csrf' });
    if (path === '/api/v1/auth/me') return json(user);
    if (path === '/api/v1/auth/oidc/config') return json({ enabled: false });
    if (path === '/api/v1/inbox/unread-count') return json({ unread: 0 });
    if (path === '/api/v1/projects/1') return json(project);
    if (path === '/api/v1/projects/1/forms/5/token' && method === 'POST') {
      return json({
        public_token: 'brand-new-token-value',
        public_path: '/forms/brand-new-token-value',
        token_prefix: 'brand-ne',
        token_created_at: '2026-01-02T00:00:00Z',
      });
    }
    if (path === '/api/v1/projects/1/forms/5/submissions') return json({ items: [] });
    if (path === '/api/v1/projects/1/forms/5') return json(form);
    if (path === '/api/v1/projects/1/forms') return json({ items: [form] });
    if (path === '/api/v1/projects/1/custom-fields') return json({ items: [] });
    if (path === '/api/v1/projects/1/members') return json({ items: [] });
    if (path === '/api/v1/workspaces/2/tags') return json({ items: [] });
    return json(
      {
        type: 'about:blank',
        title: 'Not Found',
        status: 404,
        detail: 'Not Found',
        code: 'not_found',
      },
      404,
    );
  });
}

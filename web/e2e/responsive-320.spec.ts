import {
  expectMinTouchTarget,
  expectNoSeriousAxe,
  screenshot,
} from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { expect, type Page, test } from '@playwright/test';

/**
 * 320px responsive verification (T74-D): primary pages must not scroll
 * horizontally at 320px, DataTable-backed views must reflow to cards,
 * and primary actions must meet the ui-components touch target
 * (--size-control-touch, 2.75rem = 44px). API responses are mocked via
 * page.route; axe runs page-level on touched views (320 project only).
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
const memberUser = {
  ...adminUser,
  id: 2,
  username: 'bob',
  email: 'bob@example.com',
  display_name: 'Bob Member',
  is_instance_admin: false,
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
function makeTask(overrides: Record<string, unknown> = {}) {
  return {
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
    assignee: { id: 9, username: 'alice', display_name: 'Alice Lee' },
    assignee_id: 9,
    creator_id: 1,
    due_date: '2026-01-02',
    start_date: null,
    estimate: null,
    completed_at: null,
    position_key: 'p1',
    version: 3,
    custom_fields: null,
    subtask_total: 0,
    subtask_done: 0,
    attachment_count: 0,
    tag_ids: [],
    watching: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}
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
const allTasks = [
  makeTask(),
  makeTask({
    id: 12,
    key: 'DSP-2',
    task_number: 2,
    title: 'Second task',
    priority: 'none',
    assignee: null,
    assignee_id: null,
    due_date: null,
  }),
];
const columnsBody = {
  board_id: 7,
  project_id: 1,
  columns: [{ status: todoStatus, wip_limit: null, task_count: allTasks.length, tasks: allTasks }],
};
const inboxEntries = [
  {
    id: 55,
    workspace_id: 1,
    project_id: 1,
    project_name: 'Dispatch Ops',
    project_key: 'DSP',
    task_id: 11,
    task_key: 'DSP-1',
    task_title: 'Fix the thing',
    actor_id: 2,
    actor: { id: 2, username: 'bob', display_name: 'Bob Member' },
    verb: 'comment.added',
    changes: { comment_id: 12 },
    is_read: false,
    created_at: '2026-01-01T10:00:00Z',
  },
];
function makeSettingsBody() {
  const field = (overrides: Record<string, unknown>) => ({
    description: 'Runtime setting managed in the database.',
    options: null,
    min: null,
    max: null,
    default: '',
    restart_required: false,
    secret: false,
    configured: false,
    ...overrides,
  });
  return {
    revision: 3,
    sections: [
      {
        id: 'general',
        title: 'General',
        description: 'Runtime logging and documentation controls.',
        fields: [
          field({
            key: 'log_level',
            label: 'Log level',
            type: 'enum',
            options: ['debug', 'info', 'warning', 'error', 'critical'],
            default: 'info',
            restart_required: true,
            group: 'runtime',
          }),
          field({
            key: 'enable_docs',
            label: 'Serve API documentation',
            type: 'boolean',
            default: false,
            restart_required: true,
            group: 'runtime',
          }),
        ],
        groups: [
          {
            id: 'runtime',
            title: 'Runtime',
            description: 'Logging verbosity and whether the API docs are served.',
            advanced: false,
            visible_when: null,
            note: null,
            anchor: 'settings-general-runtime',
          },
        ],
      },
      {
        id: 'oidc',
        title: 'Single sign-on',
        description: 'Optional OpenID Connect single sign-on.',
        fields: [
          field({
            key: 'oidc_enabled',
            label: 'Enable single sign-on',
            type: 'boolean',
            default: false,
            group: 'sso',
          }),
          field({
            key: 'oidc_issuer_url',
            label: 'Issuer URL',
            type: 'string',
            default: '',
            group: 'provider',
          }),
          field({
            key: 'oidc_client_id',
            label: 'Client ID',
            type: 'string',
            default: '',
            group: 'provider',
          }),
          field({
            key: 'oidc_client_secret',
            label: 'Client secret',
            type: 'string',
            default: '',
            secret: true,
            configured: true,
            group: 'client-secret',
            description:
              'Confidential-client secret. Write-only: stored encrypted and never returned.',
          }),
          field({
            key: 'oidc_redirect_uri',
            label: 'Redirect URI',
            type: 'string',
            default: '',
            group: 'provider',
          }),
        ],
        groups: [
          {
            id: 'sso',
            title: 'Single sign-on',
            description: 'Turn the OIDC login flow on or off.',
            advanced: false,
            visible_when: null,
            note: null,
            anchor: 'settings-oidc-sso',
          },
          {
            id: 'provider',
            title: 'Identity provider',
            description: 'Issuer, client registration and callback URL.',
            advanced: false,
            visible_when: { oidc_enabled: 'true' },
            note: 'Used when single sign-on is enabled.',
            anchor: 'settings-oidc-provider',
          },
          {
            id: 'client-secret',
            title: 'Client credentials',
            description: 'Write-only confidential-client secret.',
            advanced: false,
            visible_when: null,
            note: null,
            anchor: 'settings-oidc-client-secret',
          },
        ],
      },
      {
        id: 'network',
        title: 'Network and cookies',
        description: 'Request-time proxy trust and secure-cookie posture.',
        fields: [
          field({
            key: 'trusted_proxies',
            label: 'Trusted proxies',
            type: 'list',
            default: [],
            description: 'Reverse proxy addresses/CIDRs.',
            group: 'proxy',
          }),
          field({
            key: 'cookie_secure',
            label: 'Secure cookies',
            type: 'boolean',
            default: false,
            group: 'cookies',
          }),
        ],
        groups: [
          {
            id: 'proxy',
            title: 'Proxy trust',
            description: 'Which reverse proxies may speak for the client.',
            advanced: false,
            visible_when: null,
            note: null,
            anchor: 'settings-network-proxy',
          },
          {
            id: 'cookies',
            title: 'Cookies',
            description: 'Secure-cookie posture.',
            advanced: false,
            visible_when: null,
            note: null,
            anchor: 'settings-network-cookies',
          },
        ],
      },
      {
        id: 'attachments',
        title: 'Attachments',
        description: 'Attachment upload limits.',
        fields: [
          field({
            key: 'attachment_max_bytes',
            label: 'Maximum upload size (bytes)',
            type: 'integer',
            default: 26214400,
            min: 1,
            group: 'uploads',
          }),
        ],
        groups: [
          {
            id: 'uploads',
            title: 'Uploads',
            description: 'Largest single attachment accepted.',
            advanced: false,
            visible_when: null,
            note: null,
            anchor: 'settings-attachments-uploads',
          },
        ],
      },
      {
        id: 'retention',
        title: 'Retention',
        description: 'Finite-retention sweep scheduling and bounds.',
        fields: [
          field({
            key: 'retention_enabled',
            label: 'Enable retention sweeps',
            type: 'boolean',
            default: true,
            restart_required: true,
            group: 'policy',
          }),
          field({
            key: 'retention_activity_days',
            label: 'Activity retention (days)',
            type: 'integer',
            default: 90,
            min: 0,
            restart_required: true,
            group: 'policy',
          }),
          field({
            key: 'retention_interval_seconds',
            label: 'Sweep interval (seconds)',
            type: 'integer',
            default: 900,
            min: 1,
            restart_required: true,
            group: 'sweep',
          }),
          field({
            key: 'retention_batch_size',
            label: 'Batch size',
            type: 'integer',
            default: 500,
            min: 1,
            restart_required: true,
            group: 'sweep',
          }),
          field({
            key: 'retention_max_per_run',
            label: 'Maximum rows per tick',
            type: 'integer',
            default: 5000,
            min: 1,
            restart_required: true,
            group: 'sweep',
          }),
        ],
        groups: [
          {
            id: 'policy',
            title: 'Retention policy',
            description: 'What is swept and how long activity is kept.',
            advanced: false,
            visible_when: null,
            note: null,
            anchor: 'settings-retention-policy',
          },
          {
            id: 'sweep',
            title: 'Sweep tuning',
            description: 'Tick cadence and work bounds.',
            advanced: true,
            visible_when: null,
            note: null,
            anchor: 'settings-retention-sweep',
          },
        ],
      },
    ],
    values: {
      log_level: 'info',
      enable_docs: false,
      oidc_enabled: false,
      oidc_issuer_url: '',
      oidc_client_id: '',
      oidc_redirect_uri: '',
      trusted_proxies: [],
      cookie_secure: false,
      attachment_max_bytes: 26214400,
      retention_enabled: true,
      retention_activity_days: 90,
      retention_interval_seconds: 900,
      retention_batch_size: 500,
      retention_max_per_run: 5000,
      oidc_client_secret_configured: true,
    },
  };
}
const apiToken = {
  id: 4,
  name: 'CI pipeline',
  scopes: ['read'],
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  last_used_at: '2026-01-02T00:00:00Z',
  expires_at: null,
  revoked_at: null,
  age_days: 0,
  days_until_expiry: null,
  rotation_due: false,
  rotation_reasons: [] as string[],
};

async function mockApi(page: Page, signedIn: boolean) {
  await page.routeWebSocket(/\/ws(\?|$)/, (socket) => {
    socket.onMessage(() => {});
  });
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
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
    if (path === '/api/v1/auth/me') {
      return signedIn
        ? json(adminUser)
        : json({ code: 'unauthorized', message: 'Not signed in.' }, 401);
    }
    if (path === '/api/v1/auth/oidc/config') return json({ enabled: true });
    if (path === '/api/v1/settings') return json(makeSettingsBody());
    if (path === '/api/v1/ws/tickets') return json({ ticket: 'pw-ticket', expires_in: 60 });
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
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      });
    }
    if (path === '/api/v1/projects/1/boards/7/columns') return json(columnsBody);
    if (path === '/api/v1/projects/1/tasks') return json({ items: allTasks });
    if (path === '/api/v1/projects/1/members') {
      return json({
        items: [
          {
            user_id: 9,
            username: 'alice',
            display_name: 'Alice Lee',
            role: 'owner',
            created_at: '2026-01-01T00:00:00Z',
          },
        ],
      });
    }
    if (path === '/api/v1/workspaces') {
      return json({
        items: [
          {
            id: 1,
            name: 'Default',
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      });
    }
    if (path === '/api/v1/saved-filters') return json({ items: [] });
    if (path === '/api/v1/inbox') return json({ items: inboxEntries });
    if (path === '/api/v1/admin/users') return json({ items: [adminUser, memberUser] });
    if (path === '/api/v1/auth/tokens') return json({ items: [apiToken] });
    if (/^\/api\/v1\/tasks\/\d+$/.test(path))
      return json({
        ...makeTask(),
        subtasks: [],
        tags: [],
        watchers: [],
        watcher_ids: [],
        relations: [],
      });
    if (/^\/api\/v1\/tasks\/\d+\/(comments|activity|attachments|subtasks)$/.test(path))
      return json({ items: [] });
    if (path === '/api/v1/activity') return json({ items: [] });
    return json({ code: 'not_found', message: 'Not Found' }, 404);
  });
}

// Kept host-local: the shared expectNoHorizontalScroll measures
// documentElement.clientWidth (excluding the vertical scrollbar), while this
// suite has always compared against window.innerWidth. Adopting the stricter
// metric is a behavior change for the desktop/tablet projects, so it is left
// for a dedicated re-baseline rather than this tooling migration.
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
  await mockApi(page, true);
});

test('login page: no h-scroll, primary buttons meet 44px touch target', async ({
  page,
}, testInfo) => {
  await mockApi(page, false);
  await page.goto('/login');
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
  await expectMinTouchTarget(page.getByRole('button', { name: 'Log in' }), {
    label: 'Log in button',
  });
  await expectMinTouchTarget(page.getByRole('link', { name: 'Continue with single sign-on' }), {
    label: 'SSO button',
  });
  await expectNoPageHorizontalScroll(page);
  if (testInfo.project.name === 'chromium-mobile-320') {
    await screenshot(page, 'login-320');
    await expectNoSeriousAxe(page);
  }
});

test('home page: no h-scroll, New project meets touch target', async ({ page }, testInfo) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'My Projects' })).toBeVisible();
  await expect(page.getByRole('link', { name: /Dispatch Ops/ })).toBeVisible();
  await expectMinTouchTarget(page.getByRole('button', { name: 'New project' }), {
    label: 'New project button',
  });
  await expectNoPageHorizontalScroll(page);
  if (testInfo.project.name === 'chromium-mobile-320') {
    await screenshot(page, 'home-320');
    await expectNoSeriousAxe(page);
  }
});

test('inbox page: entries reflow, actions meet touch target', async ({ page }, testInfo) => {
  await page.goto('/inbox');
  const entry = page.getByRole('button', { name: /Fix the thing/ });
  await expect(entry).toBeVisible();
  await expectMinTouchTarget(entry, { label: 'Inbox entry' });
  await expectMinTouchTarget(page.getByRole('button', { name: 'Mark all read' }), {
    label: 'Mark all read button',
  });
  await expectNoPageHorizontalScroll(page);
  if (testInfo.project.name === 'chromium-mobile-320') {
    await screenshot(page, 'inbox-320');
    await expectNoSeriousAxe(page);
  }
});

test('admin users: cards at 320, table at desktop, actions >= 44px', async ({ page }, testInfo) => {
  const is320 = testInfo.project.name === 'chromium-mobile-320';
  await page.goto('/users');
  await expect(page.getByRole('heading', { name: 'Users' })).toBeVisible();
  if (is320) {
    await expect(page.locator('li', { hasText: 'Bob Member' }).first()).toBeVisible();
  } else {
    await expect(page.getByText('Bob Member').first()).toBeVisible();
  }
  await expectMinTouchTarget(page.getByRole('button', { name: 'Add user' }), {
    label: 'Add user button',
  });
  if (is320) {
    await expect(page.locator('table')).toBeHidden();
    const cardEdit = page.locator('li button[aria-label="Edit bob"]');
    await expect(cardEdit).toBeVisible();
    await expectMinTouchTarget(cardEdit, { label: 'Card Edit button' });
    await expectMinTouchTarget(page.locator('li button[aria-label="Reset password for bob"]'), {
      label: 'Card Reset password button',
    });
    await screenshot(page, 'admin-users-320');
  } else {
    await expect(page.locator('table')).toBeVisible();
    await expect(page.locator('li button[aria-label="Edit bob"]')).toBeHidden();
  }
  await expectNoPageHorizontalScroll(page);
  if (is320) await expectNoSeriousAxe(page);
});

test('project list view: task cards at 320, table at desktop, keyboard opens', async ({
  page,
}, testInfo) => {
  const is320 = testInfo.project.name === 'chromium-mobile-320';
  await page.goto('/projects/1?view=list');
  // Header actions (Board/List, exports, New task) must never clip offscreen.
  await page.getByRole('button', { name: 'Export' }).click();
  const exportCsv = page.getByRole('menuitem', { name: 'Export CSV' });
  await expect(exportCsv).toBeVisible();
  const exportBox = await exportCsv.boundingBox();
  expect(exportBox?.x ?? -1).toBeGreaterThanOrEqual(0);
  expect((exportBox?.x ?? 0) + (exportBox?.width ?? 9999)).toBeLessThanOrEqual(
    page.viewportSize()?.width ?? 320,
  );
  await page.keyboard.press('Escape');
  if (is320) {
    await expect(page.locator('li', { hasText: 'Fix the thing' }).first()).toBeVisible();
  } else {
    await expect(page.getByText('Fix the thing').first()).toBeVisible();
  }
  if (is320) {
    await expect(page.locator('table')).toBeHidden();
    const card = page.getByRole('button', { name: /Fix the thing/ });
    await expect(card).toBeVisible();
    await expectMinTouchTarget(card, { label: 'Task card button' });
    await screenshot(page, 'project-list-320');
    await card.focus();
    await expect(card).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/task=11/);
  } else {
    await expect(page.locator('table')).toBeVisible();
  }
  await expectNoPageHorizontalScroll(page);
  if (is320) await expectNoSeriousAxe(page);
});

test('project board view: no page h-scroll at 320 (columns stack)', async ({ page }, testInfo) => {
  await page.goto('/projects/1?view=board');
  await expect(page.getByText('Fix the thing').first()).toBeVisible();
  await expectNoPageHorizontalScroll(page);
  if (testInfo.project.name === 'chromium-mobile-320') await screenshot(page, 'project-board-320');
});

test('my tasks page: no h-scroll at 320', async ({ page }, testInfo) => {
  await page.goto('/my-tasks');
  await expect(page.getByRole('heading', { name: 'My Tasks' })).toBeVisible();
  await expect(page.getByRole('link', { name: /Fix the thing/ })).toBeVisible();
  await expectNoPageHorizontalScroll(page);
  if (testInfo.project.name === 'chromium-mobile-320') {
    await screenshot(page, 'my-tasks-320');
    await expectNoSeriousAxe(page);
  }
});

test('tokens page: primary actions meet touch target, no h-scroll', async ({ page }, testInfo) => {
  await page.goto('/settings/tokens');
  await expect(page.getByRole('heading', { name: 'API tokens' })).toBeVisible();
  await expectMinTouchTarget(page.getByRole('button', { name: 'Create token' }), {
    label: 'Create token button',
  });
  await expectMinTouchTarget(page.getByRole('button', { name: 'Revoke CI pipeline' }), {
    label: 'Revoke button',
  });
  await expectNoPageHorizontalScroll(page);
  if (testInfo.project.name === 'chromium-mobile-320') {
    await screenshot(page, 'tokens-320');
    await expectNoSeriousAxe(page);
  }
});

test('settings page: grouped one-column layout, touch targets, no h-scroll', async ({
  page,
}, testInfo) => {
  await page.goto('/settings');
  await expect(page.getByRole('heading', { name: 'Settings', exact: true })).toBeVisible();
  // Section headings are h2; group disclosures below them are h3 with
  // overlapping names ("Single sign-on", "Retention policy", ...).
  const sectionHeading = (name: string) =>
    page.getByRole('heading', { name, exact: true, level: 2 });
  await expect(sectionHeading('General')).toBeVisible();
  await expect(sectionHeading('Single sign-on')).toBeVisible();
  await expect(sectionHeading('Retention')).toBeVisible();
  await expect(page.getByLabel('Client secret')).toHaveValue('');
  // Exact: the group header summary also contains "… secrets configured".
  await expect(page.getByText('Configured', { exact: true })).toBeVisible();
  await expectMinTouchTarget(page.getByRole('button', { name: 'Runtime' }), {
    label: 'Runtime group disclosure',
  });
  await expectMinTouchTarget(page.getByRole('button', { name: 'Save changes' }), {
    label: 'Save changes button',
  });
  await expectMinTouchTarget(page.getByRole('button', { name: 'Discard changes' }), {
    label: 'Discard changes button',
  });
  await expectMinTouchTarget(page.getByRole('button', { name: 'Clear secret' }), {
    label: 'Clear secret button',
  });
  await expectNoPageHorizontalScroll(page);
  if (testInfo.project.name === 'chromium-mobile-320') {
    await screenshot(page, 'settings-320');
    await expectNoSeriousAxe(page);
  }
});

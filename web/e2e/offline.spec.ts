import { expect, type Page, test } from '@playwright/test';

/**
 * PWA + offline queue flow (E25): the manifest is linked, writes made while
 * offline are queued with visible state, replay when the connection returns,
 * and a version conflict is surfaced for resolution instead of being
 * overwritten. Connectivity is toggled in the page (navigator.onLine plus the
 * online/offline events) so the client behaviour is exercised deterministically
 * without depending on network emulation; every API response is mocked.
 */

const user = {
  id: 1,
  username: 'alice',
  email: 'alice@example.com',
  display_name: 'Alice Admin',
  is_instance_admin: false,
  is_disabled: false,
  has_password: true,
  last_login_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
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
const inProgressStatus = {
  ...todoStatus,
  id: 11,
  name: 'In Progress',
  position_key: 'b',
  category: 'in_progress',
  is_default: false,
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
    assignee: null,
    assignee_id: null,
    // EAB-97 added the full assignee set; TaskDetailAssignees maps over it.
    assignees: [],
    creator_id: 1,
    due_date: null,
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
const board = {
  id: 7,
  project_id: 1,
  name: 'Board',
  is_default: true,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};
const task = makeTask();

interface NetworkState {
  offline: boolean;
}

async function mockApi(page: Page, state: NetworkState = { offline: false }) {
  const createdTasks: string[] = [];
  await page.routeWebSocket(/\/ws(\?|$)/, (socket) => {
    socket.onMessage(() => {});
  });
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    // Cold-offline split: the network-only session probes fail, while reads
    // the service worker would have cached still answer.
    if (state.offline && (path === '/api/v1/auth/me' || path === '/api/v1/setup/status')) {
      return route.abort('internetdisconnected');
    }
    if (path === '/api/v1/setup/status') return json({ needs_admin: false, setup_completed: true });
    if (path === '/api/v1/auth/csrf') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        headers: { 'Set-Cookie': 'dispatch_csrf=e2e-csrf; Path=/' },
        body: JSON.stringify({ csrf_token: 'e2e-csrf' }),
      });
    }
    if (path === '/api/v1/auth/me') return json(user);
    if (path === '/api/v1/auth/oidc/config') return json({ enabled: false });
    if (path === '/api/v1/ws/tickets') return json({ ticket: 'e2e-ticket', expires_in: 60 });
    if (path === '/api/v1/projects') return json({ items: [project] });
    if (path === '/api/v1/projects/1') return json(project);
    if (path === '/api/v1/projects/1/boards') return json({ items: [board] });
    if (path === '/api/v1/projects/1/boards/7/columns') {
      return json({
        board_id: 7,
        project_id: 1,
        columns: [
          {
            status: todoStatus,
            wip_limit: null,
            task_count: 1,
            tasks: [task],
          },
          {
            status: inProgressStatus,
            wip_limit: null,
            task_count: 0,
            tasks: [],
          },
        ],
      });
    }
    if (path === '/api/v1/projects/1/tasks' && method === 'GET') return json({ items: [task] });
    if (path === '/api/v1/projects/1/tasks' && method === 'POST') {
      const payload = request.postDataJSON() as { title?: string };
      createdTasks.push(payload.title ?? '');
      return json(makeTask({ id: 99, key: 'DSP-99', task_number: 99, title: payload.title }), 201);
    }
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
    if (path === '/api/v1/projects/1/custom-fields') return json({ items: [] });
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
    if (path === '/api/v1/workspaces/1/tags') return json({ items: [] });
    if (path === '/api/v1/saved-filters') return json({ items: [] });
    if (path === '/api/v1/tasks/11' && method === 'GET') {
      return json({
        ...task,
        subtasks: [],
        tags: [],
        watchers: [],
        watcher_ids: [],
        relations: [],
        statuses: [todoStatus, inProgressStatus],
      });
    }
    if (path === '/api/v1/tasks/11' && method === 'PATCH') {
      return route.fulfill({
        status: 409,
        contentType: 'application/problem+json',
        body: JSON.stringify({
          type: 'about:blank',
          title: 'Conflict',
          status: 409,
          detail: 'This task changed on the server.',
          code: 'version_conflict',
        }),
      });
    }
    if (/^\/api\/v1\/tasks\/11\/(comments|activity|attachments|subtasks|relations)$/.test(path)) {
      return json({ items: [] });
    }
    return json({ code: 'not_found', detail: 'Not Found' }, 404);
  });
  return { createdTasks, state };
}

/**
 * Toggle connectivity for the page and (optionally) for the mocked network.
 * The flag also survives a reload through localStorage, so a cold offline
 * reopen starts with navigator.onLine already false.
 */
async function setOnline(page: Page, online: boolean, state?: NetworkState) {
  if (state) state.offline = !online;
  await page.evaluate((next) => {
    try {
      window.localStorage.setItem('e2e:offline', next ? '0' : '1');
    } catch {
      // about:blank has no storage
    }
    Object.defineProperty(navigator, 'onLine', { configurable: true, get: () => next });
    window.dispatchEvent(new Event(next ? 'online' : 'offline'));
  }, online);
}

test('links the web manifest and theme metadata', async ({ page }) => {
  await mockApi(page);
  await page.goto('/');
  await expect(page.locator('link[rel="manifest"]')).toHaveAttribute('href', /manifest\.json$/);
  await expect(page.locator('meta[name="theme-color"]').first()).toHaveAttribute('content', /#/);
});

test('queues a task created offline and syncs it when back online', async ({ page }) => {
  const { createdTasks } = await mockApi(page);
  await page.goto('/projects/1?view=list');
  await expect(page.getByRole('button', { name: 'New task' })).toBeVisible();

  await setOnline(page, false);
  await page.getByRole('button', { name: 'New task' }).click();
  await page.getByRole('textbox', { name: 'Title' }).fill('Offline created task');
  await page.getByRole('button', { name: 'Create task' }).click();

  await expect(page.getByText(/Task saved offline/)).toBeVisible();
  await expect(page.getByText(/1 change waiting to sync/)).toBeVisible();
  await page.getByRole('button', { name: 'View offline changes' }).click();
  await expect(page.getByText('Create task "Offline created task"')).toBeVisible();
  await expect(page.getByText('Pending', { exact: true })).toBeVisible();

  await setOnline(page, true);

  // The banner (and the panel it owns) disappears once the queue drains.
  await expect(page.getByText(/waiting to sync/)).toBeHidden();
  await expect.poll(() => createdTasks).toEqual(['Offline created task']);
});

test('cold offline reopen keeps the user queue, blocks writes and replays after reconnect', async ({
  page,
}) => {
  const { createdTasks, state } = await mockApi(page);
  await page.addInitScript(() => {
    try {
      const offline = window.localStorage.getItem('e2e:offline') === '1';
      Object.defineProperty(navigator, 'onLine', { configurable: true, get: () => !offline });
    } catch {
      // about:blank has no storage
    }
  });
  await page.goto('/projects/1?view=list');
  await expect(page.getByRole('button', { name: 'New task' })).toBeVisible();

  // Queue one write while the session is still live.
  await setOnline(page, false, state);
  await page.getByRole('button', { name: 'New task' }).click();
  await page.getByRole('textbox', { name: 'Title' }).fill('Offline created task');
  await page.getByRole('button', { name: 'Create task' }).click();
  await expect(page.getByText(/1 change waiting to sync/)).toBeVisible();

  // Cold reopen: the session probe fails, only the stored profile and the
  // cached reads (mocked here) remain.
  await page.reload();
  await expect(page.getByText(/1 change waiting to sync/)).toHaveCount(1, { timeout: 20_000 });
  await expect(page.getByText(/Changes are disabled until you reconnect/)).toBeVisible();

  // A write here must be refused, never queued into a shared anonymous queue.
  await page.getByRole('button', { name: 'New task' }).click();
  await page.getByRole('textbox', { name: 'Title' }).fill('Should not queue');
  await page.getByRole('button', { name: 'Create task' }).click();
  await expect(page.getByText(/Reconnect to make changes/)).toBeVisible();
  const queueKeys = await page.evaluate(async () => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open('dispatch-offline', 2);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    const keys = await new Promise<IDBValidKey[]>((resolve, reject) => {
      const request = db.transaction('queue', 'readonly').objectStore('queue').getAllKeys();
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
    db.close();
    return keys.map(String);
  });
  expect(queueKeys).toEqual(['operations:1']);

  // Reconnect: the same user's queue replays (and the refused write did not).
  await setOnline(page, true, state);
  await expect(page.getByText(/waiting to sync/)).toBeHidden({ timeout: 20_000 });
  await expect.poll(() => createdTasks).toEqual(['Offline created task']);
});

test('surfaces a version conflict for a queued update instead of overwriting', async ({ page }) => {
  await mockApi(page);
  await page.goto('/projects/1?view=list&task=11');
  await expect(page.locator('#task-detail-status')).toBeVisible();

  await setOnline(page, false);
  await page.locator('#task-detail-status').selectOption({ label: 'In Progress' });
  await expect(page.getByText(/1 change waiting to sync/)).toBeVisible();
  // The slideover is modal (the page behind it is inert), so close it before
  // reaching the banner.
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toBeHidden();

  await setOnline(page, true);

  await expect(page.getByText(/1 change needs attention/)).toBeVisible();
  await page.getByRole('button', { name: 'View offline changes' }).click();
  await expect(page.getByText(/conflicts with a newer task version/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Use latest version' })).toBeVisible();
});

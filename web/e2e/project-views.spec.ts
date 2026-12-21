import { expectNoSeriousAxe } from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { expect, type Page, test } from '@playwright/test';

/**
 * Project views (EAB-83): layout switching, applying a shared saved view and
 * calendar rescheduling. Every API response is mocked via page.route, so the
 * run needs no backend; the drag test dispatches real HTML5 drag events with
 * a DataTransfer handle, and the conflict test pins a 409 version_conflict.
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
  key_prefix: 'DSP',
  role: 'member',
  is_archived: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};
const timelineView = {
  id: 6,
  name: 'Timeline shared',
  project_id: 1,
  criteria: {},
  layout: 'timeline',
  sort: null,
  group_by: 'status',
  visible_columns: [],
  sharing: 'project',
  owner_id: 2,
  owner_display_name: 'Bob Member',
  is_default: false,
  version: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};
const savedView = {
  id: 5,
  name: 'Calendar shared',
  project_id: 1,
  criteria: { status_ids: [10] },
  layout: 'calendar',
  sort: 'priority:desc',
  group_by: 'status',
  visible_columns: ['key', 'title'],
  sharing: 'project',
  owner_id: 2,
  owner_display_name: 'Bob Member',
  is_default: false,
  version: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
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
    assignees: [
      { user: { id: 9, username: 'alice', display_name: 'Alice Lee' }, is_primary: true },
    ],
    is_milestone: false,
    is_blocked: false,
    blocked_by_count: 0,
    blocks_count: 0,
    reminder_lead_minutes: null,
    creator_id: 1,
    due_date: '2026-01-05',
    start_date: null,
    estimate: null,
    completed_at: null,
    position_key: 'p1',
    version: 3,
    custom_fields: null,
    custom_field_values: [],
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

interface MockState {
  patchBody: Record<string, unknown> | null;
  patchFailuresRemaining: number;
  createdViewBody: Record<string, unknown> | null;
  tasks: ReturnType<typeof makeTask>[];
}

async function mockApi(page: Page): Promise<MockState> {
  const state: MockState = {
    patchBody: null,
    patchFailuresRemaining: 0,
    createdViewBody: null,
    tasks: [
      makeTask(),
      makeTask({
        id: 12,
        key: 'DSP-2',
        task_number: 2,
        title: 'Second task',
        due_date: '2026-01-07',
      }),
    ],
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
        headers: { 'Set-Cookie': 'dispatch_csrf=pw-csrf; Path=/' },
        body: JSON.stringify({ csrf_token: 'pw-csrf' }),
      });
    }
    if (path === '/api/v1/auth/me') return json(adminUser);
    if (path === '/api/v1/auth/oidc/config') return json({ enabled: false });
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
    if (path === '/api/v1/projects/1/boards/7/columns') {
      return json({
        board_id: 7,
        project_id: 1,
        columns: [{ status: todoStatus, wip_limit: null, task_count: 2, tasks: state.tasks }],
      });
    }
    if (path === '/api/v1/projects/1/tasks') return json({ items: state.tasks });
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
    if (path === '/api/v1/projects/1/overview') {
      return json({
        project_id: 1,
        brief_json: {
          root: {
            type: 'root',
            children: [
              {
                type: 'paragraph',
                children: [{ type: 'text', text: 'Ship the overview' }],
              },
            ],
          },
        },
        brief_text: 'Ship the overview',
        key_facts: [{ label: 'Owner', value: 'Ada' }],
        resources: [
          {
            id: 3,
            project_id: 1,
            label: 'Docs',
            url: 'https://example.com/docs',
            position_key: 'a',
            created_by: null,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
        health: 'at_risk',
        latest_status_update: {
          id: 7,
          state: 'at_risk',
          title: 'Dependency slip',
          author_id: 9,
          created_at: '2026-01-01T00:00:00Z',
        },
        version: 2,
        updated_by: null,
        updated_at: '2026-01-01T00:00:00Z',
      });
    }
    if (path === '/api/v1/projects/1/status-updates') {
      return json({
        items: [
          {
            id: 7,
            project_id: 1,
            author_id: 9,
            author: { id: 9, username: 'alice', display_name: 'Alice Lee' },
            state: 'at_risk',
            title: 'Dependency slip',
            body_json: null,
            body_text: 'Waiting on the vendor.',
            edited_at: null,
            version: 1,
            comment_count: 0,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      });
    }
    if (/^\/api\/v1\/projects\/1\/status-updates\/\d+\/comments$/.test(path)) {
      return json({ items: [] });
    }
    if (path === '/api/v1/workspaces') {
      return json({
        items: [
          {
            id: 1,
            name: 'Default',
            slug: 'default',
            description: null,
            role: 'member',
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      });
    }
    if (path === '/api/v1/saved-filters' && method === 'POST') {
      state.createdViewBody = route.request().postDataJSON() as Record<string, unknown>;
      return json({ ...savedView, id: 6, ...state.createdViewBody }, 201);
    }
    if (path === '/api/v1/saved-filters') return json({ items: [savedView, timelineView] });
    if (path === '/api/v1/activity') return json({ items: [] });
    if (path === '/api/v1/tasks/11' && method === 'PATCH') {
      state.patchBody = route.request().postDataJSON() as Record<string, unknown>;
      if (state.patchFailuresRemaining > 0) {
        state.patchFailuresRemaining -= 1;
        // The server advanced meanwhile: the refetch the page triggers on the
        // 409 must deliver the newer version for the retry to succeed.
        state.tasks = state.tasks.map((task) =>
          task.id === 11 ? { ...task, version: task.version + 1 } : task,
        );
        return json(
          {
            type: 'about:blank',
            title: 'Conflict',
            status: 409,
            detail: 'This task changed on the server.',
            code: 'version_conflict',
          },
          409,
        );
      }
      const dueDate = String(state.patchBody.due_date);
      state.tasks = state.tasks.map((task) =>
        task.id === 11 ? { ...task, due_date: dueDate, version: task.version + 1 } : task,
      );
      return json(state.tasks[0]);
    }
    if (/^\/api\/v1\/tasks\/\d+$/.test(path)) {
      return json({
        ...state.tasks[0],
        subtasks: [],
        tags: [],
        watchers: [],
        watcher_ids: [],
        relations: [],
      });
    }
    if (/^\/api\/v1\/tasks\/\d+\/(comments|activity|attachments|subtasks)$/.test(path)) {
      return json({ items: [] });
    }
    return json({ code: 'not_found', message: 'Not Found' }, 404);
  });
  return state;
}

let state: MockState;

test.beforeEach(async ({ page }) => {
  state = await mockApi(page);
});

test('view switcher keeps the layout in the URL', async ({ page }) => {
  await page.goto('/projects/1');
  // Calendar is explicit on every viewport (List is already the 320px default).
  await page.getByRole('tab', { name: 'Calendar' }).click();
  await expect(page).toHaveURL(/view=calendar/);
  await expect(page.getByRole('tab', { name: 'Calendar' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await expect(page.getByRole('button', { name: 'Today' })).toBeVisible();

  await page.getByRole('tab', { name: 'Week' }).click();
  await expect(page).toHaveURL(/calendar=week/);
  await page.getByRole('button', { name: 'Next period' }).click();
  await expect(page).toHaveURL(/date=/);

  await page.getByRole('tab', { name: 'List' }).click();
  await expect(page).toHaveURL(/view=list/);
  await expect(page.getByRole('tab', { name: 'List' })).toHaveAttribute('aria-selected', 'true');
});

test('overview tab shows the brief, resources, health and status history', async ({ page }) => {
  await page.goto('/projects/1?view=overview');
  await expect(page.getByRole('tab', { name: 'Overview' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await expect(page.getByRole('heading', { name: 'Project brief' })).toBeVisible();
  await expect(page.getByText('Ship the overview')).toBeVisible();
  await expect(page.getByText('Health: At risk').first()).toBeVisible();
  await expect(page.getByRole('link', { name: /Docs/ })).toHaveAttribute(
    'href',
    'https://example.com/docs',
  );
  await expect(page.getByText('Dependency slip')).toBeVisible();
});

test('applying a shared saved view materialises its whole state', async ({ page }) => {
  await page.goto('/projects/1');
  await page.getByRole('button', { name: 'Calendar shared', exact: true }).click();
  await expect(page).toHaveURL(/view=calendar/);
  await expect(page).toHaveURL(/status_id=10/);
  await expect(page).toHaveURL(/sort=priority%3Adesc/);
  await expect(page).toHaveURL(/group_by=status/);
  await expect(page).toHaveURL(/columns=key%2Ctitle/);
  await expect(page.getByRole('tab', { name: 'Calendar' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
});

test('applying a timeline saved view switches to the timeline layout', async ({ page }) => {
  await page.goto('/projects/1');
  await page.getByRole('button', { name: 'Timeline shared', exact: true }).click();
  await expect(page).toHaveURL(/view=timeline/);
  await expect(page).toHaveURL(/group_by=status/);
  await expect(page.getByRole('tab', { name: 'Timeline' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
});

test('timeline drag reschedules a task with its version', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name.includes('mobile'), 'the timeline chart is desktop-only');
  await page.goto('/projects/1?view=timeline&date=2026-01-15&zoom=day');
  const handle = page.getByTestId('timeline-task-11');
  await expect(handle).toBeVisible();
  await handle.scrollIntoViewIfNeeded();
  // Axe before the drag: the success toast it triggers is a separate
  // surface and would be audited instead of the timeline.
  await expectNoSeriousAxe(page);
  const box = await handle.boundingBox();
  if (box === null) throw new Error('timeline bar has no bounding box');
  const bar = page.getByTestId('timeline-bar-11');
  const beforeLeft = await bar.evaluate((element) => element.style.left);
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 72, box.y + box.height / 2, { steps: 6 });
  expect(await bar.evaluate((element) => element.style.left)).not.toBe(beforeLeft);
  await page.mouse.up();
  await expect.poll(() => state.patchBody).toMatchObject({ due_date: '2026-01-07', version: 3 });
});

test('clicking a short one-day bar opens the date dialog', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name.includes('mobile'), 'the timeline chart is desktop-only');
  await page.goto('/projects/1?view=timeline&date=2026-01-15&zoom=week');
  // DSP-1 has only a due date: one day is 12px at week zoom, narrower than
  // two resize handles, so the whole bar must stay a dialog target.
  const handle = page.getByTestId('timeline-task-11');
  await handle.scrollIntoViewIfNeeded();
  await handle.click();
  await expect(page.getByLabel('Start date')).toBeVisible();
});

test('timeline falls back to the read-only list under 768px', async ({ page }, testInfo) => {
  test.skip(!testInfo.project.name.includes('mobile'), 'the fallback is the narrow layout');
  await page.goto('/projects/1?view=timeline');
  await expect(page.getByTestId('timeline-list-fallback')).toBeVisible();
  await expect(page.getByTestId('timeline-scroll')).toBeHidden();
});

test('dragging a calendar task reschedules it with its version', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name.includes('mobile'), 'drag targets the desktop grid');
  await page.goto('/projects/1?view=calendar&date=2026-01-15');
  const dataTransfer = await page.evaluateHandle(() => new DataTransfer());
  await page.getByTestId('calendar-task-11').dispatchEvent('dragstart', { dataTransfer });
  const target = page.getByTestId('calendar-day-2026-01-06');
  await target.dispatchEvent('dragover', { dataTransfer });
  await target.dispatchEvent('drop', { dataTransfer });
  await expect.poll(() => state.patchBody).toEqual({ due_date: '2026-01-06', version: 3 });
  await expect(
    page.getByTestId('calendar-day-2026-01-06').getByText('Fix the thing'),
  ).toBeVisible();
});

test('keyboard reschedule conflicts once, then retries with the refreshed version', async ({
  page,
}) => {
  state.patchFailuresRemaining = 1;
  await page.goto('/projects/1?view=calendar&date=2026-01-15');
  await page
    .locator(
      '[data-testid="calendar-reschedule-11"]:visible, [data-testid="agenda-reschedule-11"]:visible',
    )
    .click();
  await page.getByLabel('New due date').fill('2026-01-06');
  await page.getByTestId('calendar-reschedule-save').click();
  await expect(page.getByText(/DSP-1 changed on the server/)).toBeVisible();
  await expect(page.getByLabel('New due date')).toBeVisible();
  expect(state.patchBody).toEqual({ due_date: '2026-01-06', version: 3 });

  // The page awaited the refetch, so the dialog now carries version 4.
  await page.getByTestId('calendar-reschedule-save').click();
  await expect(page.getByRole('dialog')).toBeHidden();
  expect(state.patchBody).toEqual({ due_date: '2026-01-06', version: 4 });
});

test('column picker and save dialog round-trip a view payload', async ({ page }) => {
  await page.goto('/projects/1?view=list');
  await expect(page.getByRole('tab', { name: 'List' })).toHaveAttribute('aria-selected', 'true');
  // Below md the filter/column controls sit behind the Filters disclosure.
  const filtersToggle = page.getByRole('button', { name: /^Filters/ });
  if (await filtersToggle.isVisible()) await filtersToggle.click();
  await page.locator('summary', { hasText: 'Columns' }).click();
  // click(), not check(): the checkbox is controlled by the URL round-trip,
  // so its checked state flips one render after the click.
  await page.getByLabel('Start column').click();
  await expect(page.getByLabel('Start column')).toBeChecked();
  await expect(page).toHaveURL(/columns=.*start_date/);

  await page.getByRole('button', { name: 'Save view' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('View name').fill('My view');
  await dialog.getByLabel('Who can see it').selectOption('project');
  await dialog.getByRole('button', { name: 'Save view' }).click();

  await expect.poll(() => state.createdViewBody).not.toBeNull();
  expect(state.createdViewBody).toMatchObject({
    name: 'My view',
    sharing: 'project',
    layout: 'list',
  });
  expect(state.createdViewBody?.visible_columns).toContain('start_date');
});

import {
  expectMinTouchTarget,
  expectNoSeriousAxe,
  screenshot,
} from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { expect, type Locator, type Page, test } from '@playwright/test';

/**
 * E01 admin surfaces end-to-end: workspace and project settings with a
 * stateful mocked API, exercised on every configured viewport (desktop,
 * tablet, 320px mobile). Each test covers one lifecycle end to end - the
 * mutations update the mock state, so the UI's refetches show the result -
 * and runs axe on the loaded page of every viewport. Screenshots are
 * 320-only evidence. The API is mocked via page.route, so no backend is
 * needed, matching the responsive-320 conventions.
 */

const ISO = '2026-01-01T00:00:00Z';

interface Member {
  user_id: number;
  username: string;
  display_name: string;
  role: string;
  created_at: string;
}

interface Status {
  id: number;
  project_id: number;
  name: string;
  color: string | null;
  position_key: string;
  category: string;
  wip_limit: number | null;
  is_default: boolean;
  created_at: string;
  updated_at: string;
}

interface Board {
  id: number;
  project_id: number;
  name: string;
  is_default: boolean;
  created_at: string;
  updated_at: string;
}

interface Workspace {
  id: number;
  name: string;
  slug: string;
  description: string | null;
  role: string;
  created_at: string;
  updated_at: string;
}

interface Project {
  id: number;
  workspace_id: number;
  name: string;
  slug: string;
  key_prefix: string;
  description: string | null;
  is_archived: boolean;
  role: string;
  created_at: string;
  updated_at: string;
  deleted: boolean;
}

interface State {
  workspace: Workspace;
  workspaceMembers: Member[];
  project: Project;
  projectMembers: Member[];
  statuses: Status[];
  boards: Board[];
  nextId: number;
}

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
const bobUser = {
  ...adminUser,
  id: 11,
  username: 'bob',
  email: 'bob@example.com',
  display_name: 'Bob Ray',
  is_instance_admin: false,
};
const ninaUser = {
  ...adminUser,
  id: 12,
  username: 'nina',
  email: 'nina@example.com',
  display_name: 'Nina New',
  is_instance_admin: false,
};
const allUsers = [adminUser, bobUser, ninaUser];

function makeState(): State {
  return {
    workspace: {
      id: 1,
      name: 'Acme',
      slug: 'acme',
      description: 'Main workspace',
      role: 'owner',
      created_at: ISO,
      updated_at: ISO,
    },
    workspaceMembers: [
      {
        user_id: 1,
        username: 'alice',
        display_name: 'Alice Admin',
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
    ],
    project: {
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
      deleted: false,
    },
    projectMembers: [
      {
        user_id: 1,
        username: 'alice',
        display_name: 'Alice Admin',
        role: 'owner',
        created_at: ISO,
      },
    ],
    statuses: [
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
    ],
    boards: [
      { id: 7, project_id: 1, name: 'Board', is_default: true, created_at: ISO, updated_at: ISO },
    ],
    nextId: 100,
  };
}

function visible(locator: Locator): Locator {
  return locator.filter({ visible: true }).first();
}

function is320(testInfo: { project: { name: string } }): boolean {
  return testInfo.project.name === 'chromium-mobile-320';
}

/** Reorder the mocked status list exactly like the backend anchor service. */
function applyStatusPosition(state: State, statusId: number, body: Record<string, unknown>) {
  const status = state.statuses.find((row) => row.id === statusId);
  if (status === undefined) return;
  const others = state.statuses.filter((row) => row.id !== statusId);
  let insertAt = others.length;
  if (typeof body.before_status_id === 'number') {
    const index = others.findIndex((row) => row.id === body.before_status_id);
    if (index >= 0) insertAt = index;
  } else if (typeof body.after_status_id === 'number') {
    const index = others.findIndex((row) => row.id === body.after_status_id);
    if (index >= 0) insertAt = index + 1;
  }
  state.statuses = [...others.slice(0, insertAt), status, ...others.slice(insertAt)];
}

async function mockApi(page: Page, state: State) {
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    const body = (): Record<string, unknown> =>
      request.postData() ? (request.postDataJSON() as Record<string, unknown>) : {};
    const json = (payload: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(payload) });
    const noContent = () => route.fulfill({ status: 204, body: '' });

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
    if (path === '/api/v1/admin/users') return json({ items: allUsers });
    if (path === '/api/v1/saved-filters') return json({ items: [] });
    if (path === '/api/v1/activity') return json({ items: [] });
    if (path === '/api/v1/workspaces/1/tags') return json({ items: [] });
    if (path === '/api/v1/inbox') return json({ items: [] });

    // Workspace ------------------------------------------------------------
    if (path === '/api/v1/workspaces' && method === 'GET') {
      return json({ items: [state.workspace] });
    }
    if (path === '/api/v1/workspaces/1' && method === 'PATCH') {
      const patch = body();
      if (typeof patch.name === 'string') state.workspace.name = patch.name;
      if (patch.description === null || typeof patch.description === 'string') {
        state.workspace.description = patch.description;
      }
      return json(state.workspace);
    }
    if (path === '/api/v1/workspaces/1' && method === 'GET') return json(state.workspace);
    if (path === '/api/v1/workspaces/1/members' && method === 'GET') {
      return json({ items: state.workspaceMembers });
    }
    if (path === '/api/v1/workspaces/1/members' && method === 'POST') {
      const patch = body();
      const user = allUsers.find((candidate) => candidate.id === Number(patch.user_id));
      const member: Member = {
        user_id: Number(patch.user_id),
        username: user?.username ?? `user${String(patch.user_id)}`,
        display_name: user?.display_name ?? `User ${String(patch.user_id)}`,
        role: String(patch.role),
        created_at: ISO,
      };
      state.workspaceMembers = [...state.workspaceMembers, member];
      return json(member, 201);
    }
    const workspaceMember = /^\/api\/v1\/workspaces\/1\/members\/(\d+)$/.exec(path);
    if (workspaceMember) {
      const userId = Number(workspaceMember[1]);
      if (method === 'PATCH') {
        const member = state.workspaceMembers.find((row) => row.user_id === userId);
        if (member === undefined) return json({ code: 'not_found', detail: 'Not found.' }, 404);
        member.role = String(body().role);
        return json(member);
      }
      if (method === 'DELETE') {
        state.workspaceMembers = state.workspaceMembers.filter((row) => row.user_id !== userId);
        return noContent();
      }
    }

    // Project --------------------------------------------------------------
    if (path === '/api/v1/projects' && method === 'GET') {
      return json({ items: state.project.deleted ? [] : [state.project] });
    }
    if (path === '/api/v1/projects/1' && method === 'GET') return json(state.project);
    if (path === '/api/v1/projects/1' && method === 'PATCH') {
      const patch = body();
      if (typeof patch.name === 'string') state.project.name = patch.name;
      if (patch.description === null || typeof patch.description === 'string') {
        state.project.description = patch.description;
      }
      if (typeof patch.is_archived === 'boolean') state.project.is_archived = patch.is_archived;
      return json(state.project);
    }
    if (path === '/api/v1/projects/1' && method === 'DELETE') {
      state.project.deleted = true;
      return noContent();
    }
    if (path === '/api/v1/projects/1/archive' && method === 'POST') {
      state.project.is_archived = true;
      return json(state.project);
    }
    if (path === '/api/v1/projects/1/boards' && method === 'GET') {
      return json({ items: state.boards });
    }
    if (path === '/api/v1/projects/1/boards/7/columns') {
      return json({ board_id: 7, project_id: 1, columns: [] });
    }
    if (path === '/api/v1/projects/1/tasks' && method === 'GET') return json({ items: [] });
    if (path === '/api/v1/projects/1/members' && method === 'GET') {
      return json({ items: state.projectMembers });
    }
    if (path === '/api/v1/projects/1/members' && method === 'POST') {
      const patch = body();
      const user = allUsers.find((candidate) => candidate.id === Number(patch.user_id));
      const member: Member = {
        user_id: Number(patch.user_id),
        username: user?.username ?? `user${String(patch.user_id)}`,
        display_name: user?.display_name ?? `User ${String(patch.user_id)}`,
        role: String(patch.role),
        created_at: ISO,
      };
      state.projectMembers = [...state.projectMembers, member];
      return json(member, 201);
    }
    const projectMember = /^\/api\/v1\/projects\/1\/members\/(\d+)$/.exec(path);
    if (projectMember) {
      const userId = Number(projectMember[1]);
      if (method === 'PATCH') {
        const member = state.projectMembers.find((row) => row.user_id === userId);
        if (member === undefined) return json({ code: 'not_found', detail: 'Not found.' }, 404);
        member.role = String(body().role);
        return json(member);
      }
      if (method === 'DELETE') {
        state.projectMembers = state.projectMembers.filter((row) => row.user_id !== userId);
        return noContent();
      }
    }

    // Statuses -------------------------------------------------------------
    if (path === '/api/v1/projects/1/statuses' && method === 'GET') {
      return json({ items: state.statuses });
    }
    if (path === '/api/v1/projects/1/statuses' && method === 'POST') {
      const patch = body();
      if (patch.is_default === true) {
        for (const row of state.statuses) row.is_default = false;
      }
      const status: Status = {
        id: state.nextId++,
        project_id: 1,
        name: String(patch.name),
        color: patch.color === null || patch.color === undefined ? null : String(patch.color),
        position_key: `z${state.statuses.length}`,
        category: String(patch.category),
        wip_limit: typeof patch.wip_limit === 'number' ? patch.wip_limit : null,
        is_default: patch.is_default === true,
        created_at: ISO,
        updated_at: ISO,
      };
      state.statuses = [...state.statuses, status];
      return json(status, 201);
    }
    const statusPath = /^\/api\/v1\/projects\/1\/statuses\/(\d+)$/.exec(path);
    if (statusPath) {
      const statusId = Number(statusPath[1]);
      if (method === 'DELETE') {
        const wasDefault = state.statuses.find((row) => row.id === statusId)?.is_default === true;
        state.statuses = state.statuses.filter((row) => row.id !== statusId);
        if (wasDefault && state.statuses.length > 0) state.statuses[0].is_default = true;
        return noContent();
      }
      const patch = body();
      const status = state.statuses.find((row) => row.id === statusId);
      if (status === undefined) return json({ code: 'not_found', detail: 'Not found.' }, 404);
      if (patch.is_default === true) {
        for (const row of state.statuses) row.is_default = false;
      }
      if (typeof patch.name === 'string') status.name = patch.name;
      if (typeof patch.category === 'string') status.category = patch.category;
      if (patch.color === null || typeof patch.color === 'string') status.color = patch.color;
      if (patch.wip_limit === null || typeof patch.wip_limit === 'number') {
        status.wip_limit = patch.wip_limit;
      }
      if (typeof patch.is_default === 'boolean') status.is_default = patch.is_default;
      applyStatusPosition(state, statusId, patch);
      return json(status);
    }

    // Boards ---------------------------------------------------------------
    if (path === '/api/v1/projects/1/boards' && method === 'POST') {
      const patch = body();
      if (patch.is_default === true) {
        for (const row of state.boards) row.is_default = false;
      }
      const board: Board = {
        id: state.nextId++,
        project_id: 1,
        name: String(patch.name),
        is_default: patch.is_default === true,
        created_at: ISO,
        updated_at: ISO,
      };
      state.boards = [...state.boards, board];
      return json(board, 201);
    }
    const boardPath = /^\/api\/v1\/projects\/1\/boards\/(\d+)$/.exec(path);
    if (boardPath) {
      const boardId = Number(boardPath[1]);
      if (method === 'DELETE') {
        state.boards = state.boards.filter((row) => row.id !== boardId);
        return noContent();
      }
      const patch = body();
      const board = state.boards.find((row) => row.id === boardId);
      if (board === undefined) return json({ code: 'not_found', detail: 'Not found.' }, 404);
      if (patch.is_default === true) {
        for (const row of state.boards) row.is_default = false;
      }
      if (typeof patch.name === 'string') board.name = patch.name;
      if (typeof patch.is_default === 'boolean') board.is_default = patch.is_default;
      return json(board);
    }

    return json({ code: 'not_found', detail: 'Not Found' }, 404);
  });
}

test.beforeEach(async ({ page }) => {
  await mockApi(page, makeState());
});

test('workspace settings: navigation, rename and member lifecycle', async ({ page }, testInfo) => {
  await page.goto('/');
  await visible(page.getByRole('link', { name: /Acme/ })).click();
  await expect(page).toHaveURL(/\/workspaces\/1\/settings$/);
  await expect(page.getByRole('heading', { name: 'Acme settings' })).toBeVisible();
  await expectNoSeriousAxe(page);

  await page.getByLabel('Name').fill('Acme Renamed');
  await page.getByRole('button', { name: 'Save workspace' }).click();
  await expect(page.getByRole('heading', { name: 'Acme Renamed settings' })).toBeVisible();

  // Own row: no doomed role select, removal is labelled as leaving.
  await expect(page.getByLabel('Role for Alice Admin')).toHaveCount(0);
  await expect(
    visible(page.getByRole('button', { name: 'Leave Alice Admin (you)' })),
  ).toBeVisible();

  await expectMinTouchTarget(page.getByRole('button', { name: 'Add member' }), {
    label: 'Add member button',
  });
  await page.getByRole('button', { name: 'Add member' }).click();
  const addDialog = page.getByRole('dialog');
  await addDialog.getByLabel('User').selectOption('12');
  await addDialog.getByLabel('Role').selectOption('admin');
  await addDialog.getByRole('button', { name: 'Add member' }).click();
  await expect(addDialog).toBeHidden();
  await expect(visible(page.getByText('Nina New'))).toBeVisible();

  const bobRole = visible(page.getByLabel('Role for Bob Ray'));
  await bobRole.selectOption('admin');
  await expect(bobRole).toHaveValue('admin');

  await visible(page.getByRole('button', { name: 'Remove Nina New' })).click();
  const removeDialog = page.getByRole('dialog');
  await expect(removeDialog.getByText(/project memberships in it are removed too/)).toBeVisible();
  await removeDialog.getByRole('button', { name: 'Remove member' }).click();
  await expect(page.getByText('Nina New').filter({ visible: true })).toHaveCount(0);

  if (is320(testInfo)) await screenshot(page, 'workspace-settings-actions-320');
});

test('project settings: navigation, details, archive and typed delete', async ({
  page,
}, testInfo) => {
  await page.goto('/projects/1');
  await visible(page.getByRole('link', { name: 'Project settings' })).click();
  await expect(page).toHaveURL(/\/projects\/1\/settings$/);
  await expect(page.getByRole('heading', { name: 'Dispatch Ops settings' })).toBeVisible();
  await expectNoSeriousAxe(page);

  await page.getByLabel('Name', { exact: true }).fill('Dispatch Ops Renamed');
  await page.getByLabel('Description', { exact: true }).fill('Updated ops description');
  await page.getByRole('button', { name: 'Save project' }).click();
  await expect(page.getByRole('heading', { name: 'Dispatch Ops Renamed settings' })).toBeVisible();

  await page.getByRole('button', { name: 'Archive project' }).click();
  await expect(page.getByRole('button', { name: 'Unarchive project' })).toBeVisible();
  await expect(page.getByText(/This project is archived/)).toBeVisible();
  await page.getByRole('button', { name: 'Unarchive project' }).click();
  await expect(page.getByRole('button', { name: 'Archive project' })).toBeVisible();

  await page.getByRole('link', { name: 'Workspace settings' }).click();
  await expect(page).toHaveURL(/\/workspaces\/1\/settings$/);
  await page.goBack();
  await expect(page.getByRole('heading', { name: 'Dispatch Ops Renamed settings' })).toBeVisible();

  await page.getByRole('button', { name: 'Delete project' }).click();
  const dialog = page.getByRole('dialog');
  const confirm = dialog.getByRole('button', { name: 'Delete project' });
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel('Type "Dispatch Ops Renamed" to confirm').fill('Dispatch Ops Renamed');
  await expect(confirm).toBeEnabled();
  await confirm.click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole('heading', { name: 'My Projects' })).toBeVisible();

  if (is320(testInfo)) await screenshot(page, 'project-settings-delete-320');
});

test('project settings: member add, role change and removal', async ({ page }, testInfo) => {
  await page.goto('/projects/1/settings');
  await expect(page.getByRole('heading', { name: 'Dispatch Ops settings' })).toBeVisible();
  await expectNoSeriousAxe(page);

  await page.getByRole('button', { name: 'Add member' }).click();
  const addDialog = page.getByRole('dialog');
  await addDialog.getByLabel('User').selectOption('11');
  await addDialog.getByLabel('Role').selectOption('viewer');
  await addDialog.getByRole('button', { name: 'Add member' }).click();
  await expect(addDialog).toBeHidden();
  await expect(visible(page.getByText('Bob Ray'))).toBeVisible();

  const bobRole = visible(page.getByLabel('Role for Bob Ray'));
  await bobRole.selectOption('member');
  await expect(bobRole).toHaveValue('member');

  await visible(page.getByRole('button', { name: 'Remove Bob Ray' })).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: 'Remove member' }).click();
  await expect(page.getByText('Bob Ray').filter({ visible: true })).toHaveCount(0);

  if (is320(testInfo)) await screenshot(page, 'project-members-320');
});

test('project settings: status and board lifecycles', async ({ page }, testInfo) => {
  await page.goto('/projects/1/settings');
  await expect(page.getByRole('heading', { name: 'Dispatch Ops settings' })).toBeVisible();
  await expectNoSeriousAxe(page);

  // Status: create with category, WIP, colour and default.
  const statusList = page.getByRole('list', { name: 'Statuses' });
  await page.getByRole('button', { name: 'New status' }).click();
  let dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name').fill('QA');
  await dialog.getByLabel('Category').selectOption('done');
  await dialog.getByLabel('WIP limit (optional)').fill('5');
  await dialog.getByLabel('Color (optional)').fill('teal');
  await dialog.getByLabel('Default status').click();
  await dialog.getByRole('button', { name: 'Create status' }).click();
  await expect(dialog).toBeHidden();
  const qaRow = statusList.locator('li', { hasText: 'QA' });
  await expect(qaRow.getByText('Done')).toBeVisible();
  await expect(qaRow.getByText('Default')).toBeVisible();
  await expect(qaRow.getByText('WIP 5')).toBeVisible();

  // Status: edit fields.
  await qaRow.getByRole('button', { name: 'Edit QA' }).click();
  dialog = page.getByRole('dialog');
  await dialog.getByLabel('WIP limit (optional)').fill('2');
  await dialog.getByLabel('Category').selectOption('in_progress');
  await dialog.getByLabel('Color (optional)').fill('blue');
  await dialog.getByRole('button', { name: 'Save status' }).click();
  await expect(dialog).toBeHidden();
  await expect(qaRow.getByText('WIP 2')).toBeVisible();
  await expect(qaRow.getByText('In progress')).toBeVisible();

  // Status: reorder up then down (QA is last after create).
  await qaRow.getByRole('button', { name: 'Move QA up' }).click();
  await expect(statusList.locator('li').nth(2)).toContainText('QA');
  await statusList.getByRole('button', { name: 'Move QA down' }).click();
  await expect(statusList.locator('li').nth(3)).toContainText('QA');

  // Status: delete.
  await qaRow.getByRole('button', { name: 'Delete QA' }).click();
  dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: 'Delete status' }).click();
  await expect(statusList.locator('li', { hasText: 'QA' })).toHaveCount(0);

  // Board: create, rename, make default, delete. The stacked success
  // toasts can cover the rows at tablet width, so these actions use the
  // keyboard path (which also proves the controls are keyboard operable).
  const boardList = page.getByRole('list', { name: 'Boards' });
  await page.getByRole('button', { name: 'New board' }).press('Enter');
  dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name').fill('Ops');
  await dialog.getByRole('button', { name: 'Create board' }).press('Enter');
  await expect(dialog).toBeHidden();
  await expect(boardList.locator('li', { hasText: 'Ops' })).toBeVisible();

  await boardList.getByRole('button', { name: 'Rename Ops' }).press('Enter');
  dialog = page.getByRole('dialog');
  await dialog.getByLabel('Name').fill('Operations');
  await dialog.getByRole('button', { name: 'Save board' }).press('Enter');
  await expect(dialog).toBeHidden();
  await expect(boardList.locator('li', { hasText: 'Operations' })).toBeVisible();

  await boardList.getByRole('button', { name: 'Make Operations the default' }).press('Enter');
  await expect(
    boardList.locator('li', { hasText: 'Operations' }).getByText('Default'),
  ).toBeVisible();

  await boardList.getByRole('button', { name: 'Delete Board' }).press('Enter');
  dialog = page.getByRole('dialog');
  await dialog.getByRole('button', { name: 'Delete board' }).press('Enter');
  await expect(boardList.locator('li', { hasText: 'Board' })).toHaveCount(0);

  if (is320(testInfo)) await screenshot(page, 'project-statuses-boards-320');
});

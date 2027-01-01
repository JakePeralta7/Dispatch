import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { expect, test } from '@playwright/test';

/**
 * Real-backend critical journey: no API mocks. The webServer starts the
 * actual FastAPI app against a fresh PostgreSQL 19 database, serves the built
 * SPA from web/dist, and captures the per-boot first-run setup token.
 *
 * First-run setup -> create workspace/project -> create task -> reload
 * (proves persistence) -> sign out -> sign in -> reopen the project and task.
 * Locators are user-visible roles/labels; there are no fixed sleeps.
 */

const SETUP_TOKEN_FILE =
  process.env.DISPATCH_E2E_SETUP_TOKEN_FILE ??
  fileURLToPath(new URL('../../test-results/e2e-state/setup-token', import.meta.url));

const USERNAME = 'journey-admin';
const DISPLAY_NAME = 'Journey Admin';
const PASSWORD = 'Correct-Horse-Battery-99!';
const WORKSPACE_NAME = 'Journey Workspace';
const PROJECT_NAME = 'Journey Project';
const KEY_PREFIX = 'JRNY';
const TASK_TITLE = 'Ship the critical journey';

test('first-run setup creates a project and task that survive sign-out and sign-in', async ({
  page,
}) => {
  const setupToken = readFileSync(SETUP_TOKEN_FILE, 'utf8').trim();
  expect(setupToken).not.toBe('');

  await test.step('first-run setup creates the instance admin', async () => {
    await page.goto('/');
    await expect(page).toHaveURL(/\/setup$/);
    await expect(page.getByRole('heading', { name: 'Set up Dispatch' })).toBeVisible();
    await page.getByLabel('Setup token').fill(setupToken);
    await page.getByLabel('Username').fill(USERNAME);
    await page.getByLabel('Display name').fill(DISPLAY_NAME);
    await page.getByLabel('Password', { exact: true }).fill(PASSWORD);
    await page.getByLabel('Confirm password').fill(PASSWORD);
    await page.getByRole('button', { name: 'Create admin account' }).click();
    await expect(page.getByRole('heading', { name: 'Setup complete' })).toBeVisible();
    await page.getByRole('button', { name: 'Open Dispatch' }).click();
    await expect(page.getByRole('heading', { name: 'My Projects' })).toBeVisible();
  });

  await test.step('create a project and task through the UI', async () => {
    await page.getByRole('button', { name: 'New project' }).click();
    const newProject = page.getByRole('dialog', { name: 'New project' });
    await expect(newProject).toBeVisible();
    await newProject.getByLabel('Workspace name').fill(WORKSPACE_NAME);
    await newProject.getByLabel('Project name').fill(PROJECT_NAME);
    await newProject.getByLabel('Key prefix').fill(KEY_PREFIX);
    await newProject.getByRole('button', { name: 'Create project' }).click();
    await expect(page.getByRole('heading', { name: PROJECT_NAME })).toBeVisible();

    await page.getByRole('button', { name: 'New task' }).click();
    const newTask = page.getByRole('dialog', { name: 'New task' });
    await expect(newTask).toBeVisible();
    await newTask.getByLabel('Title').fill(TASK_TITLE);
    await newTask.getByRole('button', { name: 'Create task' }).click();
    await expect(newTask).toBeHidden();
    await expect(page.getByText(`${KEY_PREFIX}-1`, { exact: true })).toBeVisible();
    await expect(page.getByText(TASK_TITLE, { exact: true })).toBeVisible();
  });

  await test.step('reloading shows the task persisted in PostgreSQL', async () => {
    await page.reload();
    await expect(page.getByRole('heading', { name: PROJECT_NAME })).toBeVisible();
    await expect(page.getByText(`${KEY_PREFIX}-1`, { exact: true })).toBeVisible();
    await expect(page.getByText(TASK_TITLE, { exact: true })).toBeVisible();
  });

  await test.step('sign out and sign back in', async () => {
    await page.getByRole('button', { name: 'Sign out' }).click();
    await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible();
    await page.getByLabel('Username').fill(USERNAME);
    await page.getByLabel('Password', { exact: true }).fill(PASSWORD);
    await page.getByRole('button', { name: 'Log in' }).click();
    await expect(page.getByRole('heading', { name: 'My Projects' })).toBeVisible();
  });

  await test.step('reopen the project and task detail', async () => {
    await page.getByRole('link', { name: new RegExp(PROJECT_NAME) }).click();
    await expect(page.getByRole('heading', { name: PROJECT_NAME })).toBeVisible();
    await page.getByText(TASK_TITLE, { exact: true }).click();
    await expect(page.getByRole('dialog', { name: `${KEY_PREFIX}-1` })).toBeVisible();
  });
});

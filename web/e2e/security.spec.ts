import { expectNoSeriousAxe } from '@jakeperalta7/ui-components/tooling/playwright.mjs';
import { expect, type Page, test } from '@playwright/test';

/**
 * E24 security surfaces with a mocked API (no backend needed):
 * the MFA login challenge, session revocation and the admin audit page.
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

interface State {
  signedIn: boolean;
  mfaPending: boolean;
  mfaEnabled: boolean;
  revokedOthers: boolean;
  eventTypeFilter: string | null;
}

function makeState(): State {
  return {
    signedIn: false,
    mfaPending: false,
    mfaEnabled: false,
    revokedOthers: false,
    eventTypeFilter: null,
  };
}

async function mockApi(page: Page, state: State) {
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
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
    if (path === '/api/v1/auth/me') {
      return state.signedIn
        ? json(adminUser)
        : json({ code: 'unauthorized', detail: 'Authentication required.' }, 401);
    }
    if (path === '/api/v1/auth/mfa') {
      if (!state.signedIn && !state.mfaPending) {
        return json({ code: 'unauthorized', detail: 'Authentication required.' }, 401);
      }
      return json({
        enabled: state.mfaEnabled,
        required: false,
        setup_required: false,
        pending_challenge: state.mfaPending,
        grace_expires_at: null,
        recovery_codes_remaining: state.mfaEnabled ? 9 : 0,
      });
    }
    if (path === '/api/v1/auth/login' && method === 'POST') {
      state.mfaPending = true;
      return json({ mfa_required: true });
    }
    if (path === '/api/v1/auth/mfa/challenge' && method === 'POST') {
      state.mfaPending = false;
      state.signedIn = true;
      return json({ user: adminUser, method: 'totp', recovery_codes_remaining: 9 });
    }
    if (path === '/api/v1/auth/sessions' && method === 'GET') {
      return json({
        items: [
          {
            id: 1,
            created_at: ISO,
            last_seen_at: ISO,
            expires_at: ISO,
            is_current: true,
            mfa_verified: true,
            ip_address: '127.0.0.1',
            user_agent: 'playwright',
          },
          ...(state.revokedOthers
            ? []
            : [
                {
                  id: 2,
                  created_at: ISO,
                  last_seen_at: ISO,
                  expires_at: ISO,
                  is_current: false,
                  mfa_verified: true,
                  ip_address: '127.0.0.2',
                  user_agent: 'other',
                },
              ]),
        ],
      });
    }
    if (path === '/api/v1/auth/sessions/revoke-others' && method === 'POST') {
      state.revokedOthers = true;
      return noContent();
    }
    if (path === '/api/v1/admin/security-events' && method === 'GET') {
      state.eventTypeFilter = url.searchParams.get('event_type');
      return json({
        items: [
          {
            id: 7,
            created_at: ISO,
            event_type: 'auth.login',
            outcome: 'failure',
            user_id: null,
            actor_id: null,
            ip_address: '127.0.0.1',
            user_agent: 'playwright',
            request_id: 'req-1',
            detail: { reason: 'invalid_credentials' },
          },
        ],
        next_before_id: null,
      });
    }
    if (path === '/api/v1/projects') return json({ items: [] });
    if (path === '/api/v1/workspaces') return json({ items: [] });
    if (path === '/api/v1/inbox/unread-count') return json({ unread: 0 });
    if (path === '/api/v1/saved-filters') return json({ items: [] });
    return json({ code: 'not_found', detail: 'Not Found' }, 404);
  });
}

test('login completes the MFA challenge before entering the app', async ({ page }) => {
  const state = makeState();
  await mockApi(page, state);
  await page.goto('/login');
  await page.getByLabel('Username').fill('alice');
  await page.getByLabel('Password').fill('some-password-12345');
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page.getByLabel('Authentication code')).toBeVisible();
  await page.getByLabel('Authentication code').fill('123456');
  await page.getByRole('button', { name: 'Verify' }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole('heading', { name: 'My Projects' })).toBeVisible();
});

test('security page revokes other sessions and has no serious axe violations', async ({
  page,
}) => {
  const state = makeState();
  state.signedIn = true;
  state.mfaEnabled = true;
  await mockApi(page, state);
  await page.goto('/settings/security');
  await expect(page.getByRole('heading', { name: 'Security' })).toBeVisible();
  await expect(page.getByText('#2')).toBeVisible();
  await expectNoSeriousAxe(page);
  await page.getByRole('button', { name: 'Revoke other sessions' }).click();
  await page.getByRole('button', { name: 'Revoke' }).click();
  await expect(page.getByText('#2')).toHaveCount(0);
});

test('admin audit page applies filters and has no serious axe violations', async ({ page }) => {
  const state = makeState();
  state.signedIn = true;
  await mockApi(page, state);
  await page.goto('/security-audit');
  await expect(page.getByRole('heading', { name: 'Security audit' })).toBeVisible();
  await expect(page.locator('code', { hasText: 'auth.login' })).toBeVisible();
  await expectNoSeriousAxe(page);
  await page.getByLabel('Event type').selectOption('auth.login');
  await page.getByRole('button', { name: 'Apply filters' }).click();
  await expect.poll(() => state.eventTypeFilter).toBe('auth.login');
});
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient, type User } from '../api/hooks';
import { errorBody, installFetchStub, makeUser, parseBody, setCsrfCookie } from '../test/fetchStub';

const admin: User = makeUser({ id: 1, username: 'alice', display_name: 'Alice Admin' });
const member: User = makeUser({
  id: 2,
  username: 'bob',
  display_name: 'Bob Member',
  email: 'bob@example.com',
  is_instance_admin: false,
});

function renderAtUsers() {
  return render(
    <MemoryRouter initialEntries={['/users']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

function stubAdminPage(
  me: User,
  handlers: {
    list?: () => { body: unknown };
    create?: (init: RequestInit) => { status?: number; body: unknown };
    patch?: (init: RequestInit) => { status?: number; body: unknown };
    reset?: (init: RequestInit) => { status?: number; body: unknown };
    invite?: () => { status?: number; body: unknown };
    resetMfa?: () => { status?: number; body: unknown };
    sessions?: () => { body: unknown };
    revokeSession?: () => { status?: number; body: unknown };
    revokeAllSessions?: () => { status?: number; body: unknown };
  },
) {
  return installFetchStub({
    '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': () => ({ body: me }),
    '/reset-password': (init) => (handlers.reset ? handlers.reset(init) : { body: member }),
    '/invitation': () =>
      handlers.invite
        ? handlers.invite()
        : { body: { sent: true, expires_at: '2026-01-08T00:00:00Z' } },
    '/mfa/reset': () => (handlers.resetMfa ? handlers.resetMfa() : { body: {} }),
    '/sessions/revoke-all': () =>
      handlers.revokeAllSessions ? handlers.revokeAllSessions() : { body: {} },
    '/sessions': (init) => {
      if ((init.method ?? 'GET') === 'DELETE') {
        return handlers.revokeSession ? handlers.revokeSession() : { body: {} };
      }
      return handlers.sessions
        ? handlers.sessions()
        : {
            body: {
              items: [
                {
                  id: 5,
                  created_at: '2026-01-01T00:00:00Z',
                  last_seen_at: '2026-01-01T00:00:00Z',
                  expires_at: '2026-01-08T00:00:00Z',
                  is_current: false,
                  mfa_verified: true,
                  ip_address: null,
                  user_agent: null,
                },
              ],
            },
          };
    },
    '/admin/users': (init) => {
      const method = init.method ?? 'GET';
      if (method === 'POST') {
        return handlers.create ? handlers.create(init) : { status: 201, body: member };
      }
      if (method === 'PATCH') {
        return handlers.patch ? handlers.patch(init) : { body: admin };
      }
      return handlers.list ? handlers.list() : { body: { items: [admin, member] } };
    },
  });
}

describe('AdminUsersPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('lists users and shows the Users nav entry for an instance admin', async () => {
    stubAdminPage(admin, {});
    renderAtUsers();

    expect(await screen.findByRole('heading', { name: 'Users' })).toBeInTheDocument();
    // Table + mobile card both render the user (CSS switches between them).
    expect((await screen.findAllByText('Bob Member')).length).toBeGreaterThan(0);
    expect(screen.getAllByText('Instance admin').length).toBeGreaterThan(0);
    expect(screen.getByRole('link', { name: 'Users' })).toBeInTheDocument();
  });

  it('redirects non-admins away and never calls the admin list endpoint', async () => {
    let listCalled = false;
    const fetchMock = stubAdminPage(member, {
      list: () => {
        listCalled = true;
        return { body: { items: [admin, member] } };
      },
    });
    renderAtUsers();

    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    expect(listCalled).toBe(false);
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/admin/users'))).toBe(false);
    expect(screen.queryByRole('link', { name: 'Users' })).not.toBeInTheDocument();
  });

  it('creates a user from the dialog and refreshes the list', async () => {
    const created: User = makeUser({
      id: 3,
      username: 'carol',
      display_name: 'Carol New',
      email: null,
      is_instance_admin: false,
    });
    let payload: Record<string, unknown> | undefined;
    let listItems: User[] = [admin, member];
    stubAdminPage(admin, {
      list: () => ({ body: { items: listItems } }),
      create: (init) => {
        payload = parseBody(init);
        listItems = [admin, member, created];
        return { status: 201, body: created };
      },
    });
    renderAtUsers();

    fireEvent.click(await screen.findByRole('button', { name: 'Add user' }));
    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'carol' } });
    fireEvent.change(screen.getByLabelText('Display name'), { target: { value: 'Carol New' } });
    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'carol-new-password-99' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create user' }));

    expect((await screen.findAllByText('Carol New')).length).toBeGreaterThan(0);
    expect(payload).toMatchObject({ username: 'carol', display_name: 'Carol New' });
    expect(payload?.password).toBe('carol-new-password-99');
    expect(payload?.is_instance_admin).toBe(false);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('surfaces the last-admin 409 when demoting the only admin', async () => {
    stubAdminPage(admin, {
      patch: () => ({
        status: 409,
        body: errorBody('last_admin', 'An instance must keep at least one active admin.'),
      }),
    });
    renderAtUsers();

    fireEvent.click(
      (await screen.findAllByRole('button', { name: 'Edit alice' }))[0] as HTMLElement,
    );
    fireEvent.click(await screen.findByRole('switch', { name: 'Instance admin' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(
      await screen.findByText('An instance must keep at least one active admin.'),
    ).toBeInTheDocument();
  });

  it('warns that reset revokes sessions and never echoes the new password', async () => {
    let resetPayload: Record<string, unknown> | undefined;
    stubAdminPage(admin, {
      reset: (init) => {
        resetPayload = parseBody(init);
        return { body: member };
      },
    });
    renderAtUsers();

    fireEvent.click(
      (await screen.findAllByRole('button', { name: 'Reset password for bob' }))[0] as HTMLElement,
    );
    expect(await screen.findByText(/revokes all of Bob Member/)).toBeInTheDocument();
    expect(screen.getByText(/existing sessions/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('New password'), {
      target: { value: 'bob-brand-new-password' },
    });
    fireEvent.change(screen.getByLabelText('Confirm new password'), {
      target: { value: 'bob-brand-new-password' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Reset password' }));

    await waitFor(() => expect(screen.queryByLabelText('New password')).not.toBeInTheDocument());
    expect(resetPayload).toEqual({ password: 'bob-brand-new-password' });
    expect(screen.queryByText(/bob-brand-new-password/)).not.toBeInTheDocument();
  });

  it('clears both password fields on a mismatch submit without calling the API', async () => {
    let resetCalled = false;
    stubAdminPage(admin, {
      reset: () => {
        resetCalled = true;
        return { body: member };
      },
    });
    renderAtUsers();

    fireEvent.click(
      (await screen.findAllByRole('button', { name: 'Reset password for bob' }))[0] as HTMLElement,
    );
    fireEvent.change(await screen.findByLabelText('New password'), {
      target: { value: 'bob-brand-new-password' },
    });
    fireEvent.change(screen.getByLabelText('Confirm new password'), {
      target: { value: 'a-different-password-999' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Reset password' }));

    expect(await screen.findByText('Passwords do not match.')).toBeInTheDocument();
    expect(screen.getByLabelText('New password')).toHaveValue('');
    expect(screen.getByLabelText('Confirm new password')).toHaveValue('');
    expect(resetCalled).toBe(false);
  });

  it('queues an invitation for a passwordless user', async () => {
    const invitee = makeUser({
      id: 3,
      username: 'carol',
      display_name: 'Carol Invitee',
      has_password: false,
      is_instance_admin: false,
    });
    let invited = false;
    stubAdminPage(admin, {
      list: () => ({ body: { items: [admin, invitee] } }),
      invite: () => {
        invited = true;
        return { body: { sent: true, expires_at: '2026-01-08T00:00:00Z' } };
      },
    });
    renderAtUsers();

    fireEvent.click(
      (
        await screen.findAllByRole('button', { name: 'Send invitation to carol' })
      )[0] as HTMLElement,
    );
    await waitFor(() => expect(invited).toBe(true));
  });

  it('resets MFA after confirmation', async () => {
    let reset = false;
    stubAdminPage(admin, {
      resetMfa: () => {
        reset = true;
        return { body: {} };
      },
    });
    renderAtUsers();

    fireEvent.click(
      (await screen.findAllByRole('button', { name: 'Reset MFA for bob' }))[0] as HTMLElement,
    );
    fireEvent.click(await screen.findByRole('button', { name: /^Reset MFA$/ }));
    await waitFor(() => expect(reset).toBe(true));
  });

  it("lists and revokes another user's sessions", async () => {
    let revoked = false;
    stubAdminPage(admin, {
      revokeSession: () => {
        revoked = true;
        return { body: {} };
      },
    });
    renderAtUsers();

    fireEvent.click(
      (await screen.findAllByRole('button', { name: 'Sessions for bob' }))[0] as HTMLElement,
    );
    expect(await screen.findByText('#5')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Revoke session 5' }));
    await waitFor(() => expect(revoked).toBe(true));
  });
});

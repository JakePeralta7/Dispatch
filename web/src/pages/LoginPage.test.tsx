import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient, type User } from '../api/hooks';
import { validateNextPath } from '../lib/nextPath';
import {
  authRoutes,
  errorBody,
  installFetchStub,
  makeUser,
  setCsrfCookie,
} from '../test/fetchStub';
import { LoginPage } from './LoginPage';

function renderLogin(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <QueryClientProvider client={createQueryClient()}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/setup" element={<h1>Setup page</h1>} />
          <Route path="/" element={<h1>Landing</h1>} />
          <Route path="/inbox" element={<h1>Inbox landing</h1>} />
          <Route path="/my-tasks" element={<h1>My Tasks landing</h1>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

const idleMfaStatus = {
  enabled: false,
  required: false,
  setup_required: false,
  pending_challenge: false,
  grace_expires_at: null,
  recovery_codes_remaining: 0,
};

const pendingMfaStatus = { ...idleMfaStatus, pending_challenge: true };

function stubLogin(
  user: User | null,
  loginStatus = 200,
  loginBody?: unknown,
  oidcEnabled = false,
  mfaStatus?: unknown,
) {
  return installFetchStub({
    ...authRoutes(() =>
      user ? { body: user } : { status: 401, body: errorBody('unauthorized', 'Not signed in.') },
    ),
    '/auth/oidc/config': () => ({ body: { enabled: oidcEnabled } }),
    '/auth/mfa/challenge': () => ({
      body: { user: makeUser(), method: 'totp', recovery_codes_remaining: 9 },
    }),
    '/auth/mfa': () =>
      mfaStatus !== undefined
        ? { body: mfaStatus }
        : user
          ? { body: idleMfaStatus }
          : { status: 401, body: errorBody('unauthorized', 'Not signed in.') },
    '/auth/login': () =>
      loginStatus === 200
        ? {
            body: loginBody ?? {
              user: user ?? makeUser(),
              mfa_required: false,
              mfa_setup_required: false,
              mfa_grace_expires_at: null,
            },
          }
        : { status: loginStatus, body: loginBody },
  });
}

describe('validateNextPath', () => {
  it('accepts same-origin absolute paths', () => {
    expect(validateNextPath('/my-tasks')).toBe('/my-tasks');
    expect(validateNextPath('/inbox?unread=1#top')).toBe('/inbox?unread=1#top');
  });

  it('rejects absolute, protocol-relative, and looping targets', () => {
    expect(validateNextPath('https://evil.example/phish')).toBe('/');
    expect(validateNextPath('//evil.example/phish')).toBe('/');
    expect(validateNextPath('/\\evil.example')).toBe('/');
    expect(validateNextPath('my-tasks')).toBe('/');
    expect(validateNextPath('/login')).toBe('/');
    expect(validateNextPath('/setup')).toBe('/');
    expect(validateNextPath(null)).toBe('/');
    expect(validateNextPath('')).toBe('/');
  });
});

describe('LoginPage', () => {
  beforeEach(() => setCsrfCookie(null));
  afterEach(() => {
    vi.unstubAllGlobals();
    document.title = '';
  });

  it('signs in and redirects to the validated next target', async () => {
    stubLogin(null);
    renderLogin('/login?next=%2Finbox');

    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'alice' } });
    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'some-password-12345' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }));

    expect(await screen.findByRole('heading', { name: 'Inbox landing' })).toBeInTheDocument();
  });

  it('falls back to / when next is an absolute URL', async () => {
    stubLogin(null);
    renderLogin('/login?next=https%3A%2F%2Fevil.example%2Fphish');

    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'alice' } });
    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'some-password-12345' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }));

    expect(await screen.findByRole('heading', { name: 'Landing' })).toBeInTheDocument();
  });

  it('shows the generic credential error and clears the password on 401', async () => {
    stubLogin(null, 401, errorBody('invalid_credentials', 'Invalid username or password.'));
    renderLogin('/login');

    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'alice' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'wrong-password-1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }));

    expect(await screen.findByText('Invalid username or password.')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText('Password')).toHaveValue(''));
  });

  it('asks for an authentication code when the login needs MFA', async () => {
    let pending = false;
    installFetchStub({
      ...authRoutes(() => ({
        status: 401,
        body: errorBody('unauthorized', 'Not signed in.'),
      })),
      '/auth/mfa/challenge': () => ({
        body: { user: makeUser(), method: 'totp', recovery_codes_remaining: 9 },
      }),
      '/auth/mfa': () => ({ body: pending ? pendingMfaStatus : idleMfaStatus }),
      '/auth/login': () => {
        pending = true;
        return { body: { mfa_required: true } };
      },
    });
    renderLogin('/login?next=%2Finbox');

    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'alice' } });
    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'some-password-12345' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }));

    fireEvent.change(await screen.findByLabelText('Authentication code'), {
      target: { value: '123456' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Verify' }));

    expect(await screen.findByRole('heading', { name: 'Inbox landing' })).toBeInTheDocument();
  });

  it('cancels a pending MFA challenge back to the password form', async () => {
    let pending = true;
    installFetchStub({
      ...authRoutes(() => ({
        status: 401,
        body: errorBody('unauthorized', 'Not signed in.'),
      })),
      '/auth/logout': () => {
        pending = false;
        return { body: {} };
      },
      '/auth/mfa': () => ({ body: pending ? pendingMfaStatus : idleMfaStatus }),
    });
    renderLogin('/login');

    await screen.findByLabelText('Authentication code');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(await screen.findByLabelText('Username')).toBeInTheDocument();
  });

  it('hides the single sign-on button while SSO is disabled', async () => {
    stubLogin(null);
    renderLogin('/login');
    await screen.findByLabelText('Username');
    expect(screen.queryByRole('link', { name: 'Continue with single sign-on' })).toBeNull();
  });

  it('shows the single sign-on button with the validated next target when enabled', async () => {
    stubLogin(null, 200, undefined, true);
    renderLogin('/login?next=%2Finbox');
    const link = await screen.findByRole('link', { name: 'Continue with single sign-on' });
    expect(link).toHaveAttribute('href', '/api/v1/auth/oidc/login?next=%2Finbox');
  });

  it('redirects an already signed-in user away from /login', async () => {
    stubLogin(makeUser());
    renderLogin('/login?next=%2Fmy-tasks');

    expect(await screen.findByRole('heading', { name: 'My Tasks landing' })).toBeInTheDocument();
  });
});

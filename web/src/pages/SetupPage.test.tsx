import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../api/hooks';
import {
  errorBody,
  installFetchStub,
  makeUser,
  parseBody,
  type StubHandler,
  setCsrfCookie,
} from '../test/fetchStub';
import { SetupPage } from './SetupPage';

const STRONG_PASSWORD = 'correct-horse-battery-staple';

function renderSetup() {
  return render(
    <MemoryRouter initialEntries={['/setup']}>
      <QueryClientProvider client={createQueryClient()}>
        <Routes>
          <Route path="/setup" element={<SetupPage />} />
          <Route path="/login" element={<h1>Log in page</h1>} />
          <Route path="/" element={<h1>Landing</h1>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

function setupRoutes(bootstrapHandler: StubHandler, statusCompleted = false) {
  return installFetchStub({
    '/setup/status': () => ({
      body: { needs_admin: !statusCompleted, setup_completed: statusCompleted },
    }),
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': () => ({ status: 401, body: errorBody('unauthorized', 'Not signed in.') }),
    '/setup/bootstrap': bootstrapHandler,
  });
}

function fillSetupForm(token = 'setup-secret-token') {
  fireEvent.change(screen.getByLabelText('Setup token'), { target: { value: token } });
  fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'alice' } });
  fireEvent.change(screen.getByLabelText('Display name'), { target: { value: 'Alice Admin' } });
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: STRONG_PASSWORD } });
  fireEvent.change(screen.getByLabelText('Confirm password'), {
    target: { value: STRONG_PASSWORD },
  });
}

describe('SetupPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
    sessionStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.title = '';
  });

  it('keeps the primary action disabled while fields are incomplete', async () => {
    setupRoutes(() => ({ status: 201, body: makeUser() }));
    renderSetup();

    const submit = await screen.findByRole('button', { name: 'Create admin account' });
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Setup token'), { target: { value: 'tok' } });
    expect(submit).toBeDisabled();
  });

  it('bootstraps, shows the completion panel without echoing secrets, and navigates home', async () => {
    let payload: Record<string, unknown> | undefined;
    setupRoutes((init) => {
      payload = parseBody(init);
      return { status: 201, body: makeUser() };
    });
    renderSetup();

    await screen.findByLabelText('Setup token');
    fillSetupForm();
    fireEvent.click(screen.getByRole('button', { name: 'Create admin account' }));

    expect(await screen.findByRole('heading', { name: 'Setup complete' })).toBeInTheDocument();
    expect(payload).toEqual({
      setup_token: 'setup-secret-token',
      username: 'alice',
      display_name: 'Alice Admin',
      password: STRONG_PASSWORD,
    });
    // Masked completion only: neither secret is rendered anywhere.
    expect(screen.queryByText(/setup-secret-token/)).not.toBeInTheDocument();
    expect(screen.queryByText(new RegExp(STRONG_PASSWORD))).not.toBeInTheDocument();
    expect(screen.getByText('Alice Admin')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Open Dispatch' }));
    expect(await screen.findByRole('heading', { name: 'Landing' })).toBeInTheDocument();
  });

  it('clears secrets after a failed attempt and never persists the token', async () => {
    setupRoutes(() => ({
      status: 401,
      body: errorBody('invalid_setup_token', 'Invalid setup token.'),
    }));
    renderSetup();

    await screen.findByLabelText('Setup token');
    fillSetupForm('wrong-secret-token');
    fireEvent.click(screen.getByRole('button', { name: 'Create admin account' }));

    expect(await screen.findByText('Invalid setup token.')).toBeInTheDocument();
    await waitFor(() => expect(document.title.startsWith('Error:')).toBe(true));

    // Token hygiene: cleared from the field and absent from both storages.
    expect(screen.getByLabelText('Setup token')).toHaveValue('');
    expect(screen.getByLabelText('Password')).toHaveValue('');
    expect(screen.getByLabelText('Confirm password')).toHaveValue('');
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
    const stored = JSON.stringify({
      local: Object.values(localStorage),
      session: Object.values(sessionStorage),
    });
    expect(stored).not.toContain('wrong-secret-token');
    expect(window.location.search).not.toContain('wrong-secret-token');
  });

  it('clears secrets on a password-mismatch submit without calling the API', async () => {
    const fetchMock = setupRoutes(() => ({ status: 201, body: makeUser() }));
    renderSetup();

    await screen.findByLabelText('Setup token');
    fillSetupForm('mismatch-secret-token');
    fireEvent.change(screen.getByLabelText('Confirm password'), {
      target: { value: 'a-different-password-999' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create admin account' }));

    expect(await screen.findByText('Passwords do not match.')).toBeInTheDocument();
    // DOM input values, not just state: all secrets cleared, non-secrets kept.
    expect(screen.getByLabelText('Setup token')).toHaveValue('');
    expect(screen.getByLabelText('Password')).toHaveValue('');
    expect(screen.getByLabelText('Confirm password')).toHaveValue('');
    expect(screen.getByLabelText('Username')).toHaveValue('alice');
    expect(screen.getByLabelText('Display name')).toHaveValue('Alice Admin');
    // Client-validation failure: no bootstrap request was made.
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/setup/bootstrap'))).toBe(
      false,
    );
  });

  it('surfaces password-policy field errors from the API (422 fields.password)', async () => {
    setupRoutes(() => ({
      status: 422,
      body: errorBody('password_policy', 'Password does not meet the policy requirements.', {
        password: ['Password must be at least 15 characters long.', 'Password is too common.'],
      }),
    }));
    renderSetup();

    await screen.findByLabelText('Setup token');
    fillSetupForm();
    fireEvent.click(screen.getByRole('button', { name: 'Create admin account' }));

    expect(
      await screen.findByText('Password must be at least 15 characters long.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Password is too common.')).toBeInTheDocument();
  });

  it('redirects to /login when setup is already completed', async () => {
    setupRoutes(() => ({ status: 409, body: errorBody('setup_completed', 'done') }), true);
    renderSetup();

    expect(await screen.findByRole('heading', { name: 'Log in page' })).toBeInTheDocument();
  });
});

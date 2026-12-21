import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient, type User } from '../api/hooks';
import { saveOfflineProfile } from '../lib/offline/offlineProfile';
import {
  errorBody,
  installFetchStub,
  makeUser,
  type StubHandler,
  setCsrfCookie,
} from '../test/fetchStub';

function renderAppAt(path: string, client = createQueryClient()) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={client}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

/** Client without query retries: failure paths resolve immediately in tests. */
function noRetryClient() {
  const client = createQueryClient();
  client.setDefaultOptions({
    queries: { ...client.getDefaultOptions().queries, retry: false },
  });
  return client;
}

function stubApp(opts: {
  completed: boolean;
  me: StubHandler;
  extra?: Record<string, StubHandler>;
}) {
  return installFetchStub({
    '/setup/status': () => ({
      body: { needs_admin: !opts.completed, setup_completed: opts.completed },
    }),
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': opts.me,
    ...(opts.extra ?? {}),
  });
}

const unauthorized: StubHandler = () => ({
  status: 401,
  body: errorBody('unauthorized', 'Not signed in.'),
});

function setOnline(online: boolean) {
  Object.defineProperty(navigator, 'onLine', { configurable: true, get: () => online });
}

describe('route guards', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    window.localStorage.clear();
    setOnline(true);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    Reflect.deleteProperty(navigator, 'onLine');
  });

  it('redirects to /setup while setup is incomplete', async () => {
    stubApp({ completed: false, me: unauthorized });
    renderAppAt('/my-tasks');

    expect(await screen.findByRole('heading', { name: 'Set up Dispatch' })).toBeInTheDocument();
    expect(screen.getByLabelText('Setup token')).toBeInTheDocument();
  });

  it('redirects an unauthenticated user to /login and lands on next after sign-in', async () => {
    const user: User = makeUser();
    let signedIn = false;
    stubApp({
      completed: true,
      me: () => (signedIn ? { body: user } : unauthorized({} as RequestInit, '')),
      extra: {
        '/auth/login': () => {
          signedIn = true;
          return { body: user };
        },
      },
    });
    renderAppAt('/my-tasks');

    fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'alice' } });
    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'some-password-12345' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }));

    expect(await screen.findByRole('heading', { name: 'My Tasks' })).toBeInTheDocument();
  });

  it('renders the authenticated shell when signed in', async () => {
    stubApp({ completed: true, me: () => ({ body: makeUser() }) });
    renderAppAt('/');

    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'My Tasks' })).toBeInTheDocument();
  });

  it('renders the shell offline from the stored profile when the session check fails', async () => {
    setOnline(false);
    saveOfflineProfile(makeUser());
    stubApp({
      completed: true,
      me: () => {
        throw new TypeError('Failed to fetch');
      },
    });
    renderAppAt('/', noRetryClient());
    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
  });

  it('never uses the offline profile for a 401 while online', async () => {
    saveOfflineProfile(makeUser());
    stubApp({ completed: true, me: unauthorized });
    renderAppAt('/my-tasks');

    expect(await screen.findByLabelText('Username')).toBeInTheDocument();
  });
});

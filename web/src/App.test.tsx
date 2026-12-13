import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { createQueryClient } from './api/hooks';
import { authRoutes, errorBody, installFetchStub, makeUser, setCsrfCookie } from './test/fetchStub';

function renderAt(path: string, signedIn: boolean) {
  installFetchStub(
    authRoutes(() =>
      signedIn
        ? { body: makeUser() }
        : { status: 401, body: errorBody('unauthorized', 'Not signed in.') },
    ),
  );
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('App shell', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('renders the Dispatch brand, nav and Dashboard placeholder at /', async () => {
    renderAt('/', true);

    expect((await screen.findAllByText('Dispatch')).length).toBeGreaterThan(0);
    expect(screen.getByRole('heading', { name: 'Dashboard' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'My Tasks' })).toHaveAttribute('href', '/my-tasks');
    expect(screen.getByRole('link', { name: 'Inbox' })).toHaveAttribute('href', '/inbox');
    expect(screen.getByRole('link', { name: 'Search' })).toHaveAttribute('href', '/search');
  });

  it('renders the My Tasks placeholder inside the shell', async () => {
    renderAt('/my-tasks', true);

    expect(await screen.findByRole('heading', { name: 'My Tasks' })).toBeInTheDocument();
  });

  it('renders /login outside the app shell chrome', async () => {
    renderAt('/login', false);

    expect(await screen.findByRole('heading', { name: 'Log in' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'My Tasks' })).not.toBeInTheDocument();
  });
});

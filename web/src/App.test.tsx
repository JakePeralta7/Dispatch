import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { createQueryClient, type User } from './api/hooks';
import { authRoutes, errorBody, installFetchStub, makeUser, setCsrfCookie } from './test/fetchStub';

interface RenderOptions {
  user?: Partial<User>;
  unread?: number;
}

function renderAt(path: string, signedIn: boolean, options: RenderOptions = {}) {
  const routes = authRoutes(() =>
    signedIn
      ? { body: makeUser(options.user) }
      : { status: 401, body: errorBody('unauthorized', 'Not signed in.') },
  );
  if (options.unread !== undefined) {
    routes['/inbox/unread-count'] = () => ({ body: { unread: options.unread } });
  }
  installFetchStub(routes);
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

function mainNav() {
  return screen.getByRole('navigation', { name: 'Main navigation' });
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
    expect(screen.getByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'My Tasks' })).toHaveAttribute('href', '/my-tasks');
    expect(screen.getByRole('link', { name: 'Inbox' })).toHaveAttribute('href', '/inbox');
    expect(screen.getByRole('link', { name: 'Search' })).toHaveAttribute('href', '/search');
  });

  it('groups the sidebar into work, planning and account sections for regular users', async () => {
    renderAt('/', true, { user: { is_instance_admin: false } });

    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    const nav = mainNav();
    expect(within(nav).getByText('Work')).toBeInTheDocument();
    expect(within(nav).getByText('Planning')).toBeInTheDocument();
    expect(within(nav).getByText('Account')).toBeInTheDocument();
    expect(within(nav).queryByText('Administration')).not.toBeInTheDocument();

    const links = within(nav).getAllByRole('link');
    expect(links.map((link) => [link.textContent?.trim(), link.getAttribute('href')])).toEqual([
      ['My Projects', '/'],
      ['My Tasks', '/my-tasks'],
      ['Approvals', '/approvals'],
      ['Inbox', '/inbox'],
      ['Search', '/search'],
      ['Dashboards', '/dashboards'],
      ['Goals', '/goals'],
      ['Portfolios', '/portfolios'],
      ['Strategy map', '/strategy'],
      ['Workload', '/workload'],
      ['Timesheets', '/timesheets'],
      ['Notifications', '/settings/notifications'],
      ['Security', '/settings/security'],
      ['API tokens', '/settings/tokens'],
    ]);
    expect(within(nav).getByRole('link', { name: 'My Projects' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('adds the administration section for instance admins', async () => {
    renderAt('/', true);

    expect(await screen.findByRole('link', { name: 'Settings' })).toBeInTheDocument();
    const nav = mainNav();
    expect(within(nav).getByText('Administration')).toBeInTheDocument();
    expect(within(nav).getByRole('link', { name: 'Users' })).toHaveAttribute('href', '/users');
    expect(within(nav).getByRole('link', { name: 'Scheduler' })).toHaveAttribute(
      'href',
      '/scheduler',
    );
    expect(within(nav).getByRole('link', { name: 'Security audit' })).toHaveAttribute(
      'href',
      '/security-audit',
    );
    expect(within(nav).getAllByRole('link')).toHaveLength(18);
  });

  it('shows the unread inbox count in the nav label', async () => {
    renderAt('/', true, { unread: 120 });

    expect(await screen.findByRole('link', { name: 'Inbox (99+)' })).toHaveAttribute(
      'href',
      '/inbox',
    );
  });

  it('hides section labels but keeps accessible link names when the sidebar is collapsed', async () => {
    localStorage.setItem('dispatch:sidebar-collapsed', '1');
    renderAt('/', true);

    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    const nav = mainNav();
    expect(within(nav).queryByText('Work')).not.toBeInTheDocument();
    expect(within(nav).queryByText('Planning')).not.toBeInTheDocument();
    expect(within(nav).getByRole('link', { name: 'My Tasks' })).toHaveAttribute(
      'title',
      'My Tasks',
    );
  });

  it('renders My Tasks inside the shell', async () => {
    renderAt('/my-tasks', true);

    expect(await screen.findByRole('heading', { name: 'My Tasks' })).toBeInTheDocument();
  });

  it('renders /login outside the app shell chrome', async () => {
    renderAt('/login', false);

    expect(await screen.findByRole('heading', { name: 'Log in' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'My Tasks' })).not.toBeInTheDocument();
  });
});

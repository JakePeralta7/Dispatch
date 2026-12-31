import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { createQueryClient, type User } from './api/hooks';
import { DISPATCH_NAV_GROUPS_STORAGE_KEY } from './components/AppShell';
import {
  authRoutes,
  errorBody,
  installFetchStub,
  makeUser,
  type StubHandler,
  setCsrfCookie,
} from './test/fetchStub';

interface RenderOptions {
  user?: Partial<User>;
  unread?: number;
  routes?: Record<string, StubHandler>;
}

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{`${location.pathname}${location.search}`}</output>;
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
  Object.assign(routes, options.routes ?? {});
  installFetchStub(routes);
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
      <LocationProbe />
    </MemoryRouter>,
  );
}

function mainNav() {
  return screen.getByRole('navigation', { name: 'Main navigation' });
}

function navLinks() {
  return within(mainNav())
    .getAllByRole('link')
    .map((link) => [link.textContent?.trim(), link.getAttribute('href')]);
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
    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'My Tasks' })).toHaveAttribute('href', '/my-tasks');
    expect(screen.getByRole('link', { name: 'Inbox' })).toHaveAttribute('href', '/inbox');
    expect(screen.getByRole('link', { name: 'Search' })).toHaveAttribute('href', '/search');
  });

  it('renders collapsible work, planning and account sections for regular users', async () => {
    renderAt('/', true, { user: { is_instance_admin: false } });

    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    const nav = mainNav();
    const work = within(nav).getByRole('button', { name: 'Work section' });
    const planning = within(nav).getByRole('button', { name: 'Planning section' });
    const account = within(nav).getByRole('button', { name: 'Account section' });

    // First visit: only the active group is expanded; the rest are collapsed subtabs.
    expect(work).toHaveAttribute('aria-expanded', 'true');
    expect(planning).toHaveAttribute('aria-expanded', 'false');
    expect(account).toHaveAttribute('aria-expanded', 'false');
    expect(
      within(nav).queryByRole('button', { name: 'Administration section' }),
    ).not.toBeInTheDocument();
    expect(navLinks()).toEqual([
      ['My Projects', '/'],
      ['My Tasks', '/my-tasks'],
      ['Approvals', '/approvals'],
      ['Inbox', '/inbox'],
      ['Search', '/search'],
    ]);
    expect(within(nav).getByRole('link', { name: 'My Projects' })).toHaveAttribute(
      'aria-current',
      'page',
    );

    fireEvent.click(planning);
    fireEvent.click(account);

    expect(planning).toHaveAttribute('aria-expanded', 'true');
    expect(account).toHaveAttribute('aria-expanded', 'true');
    expect(navLinks()).toEqual([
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
  });

  it('toggles a group and removes its links from the tab order while collapsed', async () => {
    renderAt('/', true);
    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    const nav = mainNav();
    const planning = within(nav).getByRole('button', { name: 'Planning section' });

    expect(planning).toHaveAttribute('type', 'button');
    expect(planning.id).toBeTruthy();
    const panel = document.getElementById(planning.getAttribute('aria-controls') ?? '');
    expect(panel).toHaveAttribute('hidden');

    fireEvent.click(planning);
    expect(planning).toHaveAttribute('aria-expanded', 'true');
    expect(within(nav).getByRole('link', { name: 'Goals' })).toBeInTheDocument();
    expect(panel).not.toHaveAttribute('hidden');
    expect(JSON.parse(localStorage.getItem(DISPATCH_NAV_GROUPS_STORAGE_KEY) ?? '[]')).toEqual([
      'planning',
      'work',
    ]);

    fireEvent.click(planning);
    expect(planning).toHaveAttribute('aria-expanded', 'false');
    expect(within(nav).queryByRole('link', { name: 'Goals' })).not.toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem(DISPATCH_NAV_GROUPS_STORAGE_KEY) ?? '[]')).toEqual([
      'work',
    ]);
  });

  it('adds the administration section for instance admins', async () => {
    renderAt('/', true);

    const admin = await screen.findByRole('button', { name: 'Administration section' });
    const nav = mainNav();
    expect(admin).toHaveAttribute('aria-expanded', 'false');
    expect(within(nav).queryByRole('link', { name: 'Users' })).not.toBeInTheDocument();

    fireEvent.click(admin);
    fireEvent.click(within(nav).getByRole('button', { name: 'Planning section' }));
    fireEvent.click(within(nav).getByRole('button', { name: 'Account section' }));

    expect(admin).toHaveAttribute('aria-expanded', 'true');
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

  it('never shows Administration to non-admins and drops stale saved state', async () => {
    localStorage.setItem(DISPATCH_NAV_GROUPS_STORAGE_KEY, JSON.stringify(['administration']));
    renderAt('/', true, { user: { is_instance_admin: false } });

    expect(await screen.findByRole('button', { name: 'Work section' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(
      screen.queryByRole('button', { name: 'Administration section' }),
    ).not.toBeInTheDocument();
    await vi.waitFor(() => {
      expect(
        JSON.parse(localStorage.getItem(DISPATCH_NAV_GROUPS_STORAGE_KEY) ?? '[]'),
      ).not.toContain('administration');
    });
  });

  it('maps /settings/security to Account rather than Administration', async () => {
    renderAt('/settings/security', true);

    const account = await screen.findByRole('button', { name: 'Account section' });
    expect(account).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: 'Administration section' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    expect(screen.getByRole('link', { name: 'Security' })).toHaveAttribute('aria-current', 'page');
  });

  it('keeps nav ids unique while the mobile drawer is open', async () => {
    renderAt('/goals', true);
    await screen.findByRole('button', { name: 'Planning section' });
    fireEvent.click(screen.getByRole('button', { name: 'Open menu' }));

    const aside = document.querySelector('aside');
    expect(aside).not.toBeNull();
    const scopes = [screen.getByRole('navigation', { name: 'Mobile navigation' }), aside];
    const ids = scopes.flatMap((scope) =>
      [...(scope?.querySelectorAll('[id]') ?? [])].map((element) => element.id),
    );
    expect(ids.length).toBeGreaterThan(0);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('closes the mobile drawer after navigating from a group', async () => {
    renderAt('/goals', true);
    expect(await screen.findByRole('button', { name: 'Planning section' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );

    fireEvent.click(screen.getByRole('button', { name: 'Open menu' }));
    const mobile = screen.getByRole('navigation', { name: 'Mobile navigation' });
    fireEvent.click(within(mobile).getByRole('link', { name: 'Goals' }));

    expect(screen.queryByRole('navigation', { name: 'Mobile navigation' })).not.toBeInTheDocument();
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

  it('renders the theme toggle and shared palette trigger in the unified header', async () => {
    renderAt('/', true);
    await screen.findByRole('heading', { name: 'My Projects' });

    const header = screen.getByRole('main').querySelector('header');
    expect(header).not.toBeNull();
    if (!header) return;

    const theme = within(header).getByRole('button', { name: /Switch to (dark|light) theme/ });
    const trigger = within(header).getByRole('button', { name: /^Search/ });
    expect(theme.parentElement).toBe(trigger.parentElement);

    const initialLabel = theme.getAttribute('aria-label');
    const initiallyLight = initialLabel === 'Switch to dark theme';
    fireEvent.click(theme);
    expect(
      within(header).getByRole('button', {
        name: initiallyLight ? 'Switch to light theme' : 'Switch to dark theme',
      }),
    ).toBeInTheDocument();
    expect(document.documentElement.classList.contains('dark')).toBe(initiallyLight);

    fireEvent.click(theme);
    expect(within(header).getByRole('button', { name: initialLabel ?? '' })).toBeInTheDocument();
    expect(document.documentElement.classList.contains('dark')).toBe(!initiallyLight);
  });

  it('opens the server-backed SearchPalette from Ctrl+K and the shared header trigger', async () => {
    const searchUrls: string[] = [];
    renderAt('/', true, {
      routes: {
        '/search': (_init, url) => {
          searchUrls.push(url);
          return {
            body: {
              items: [
                {
                  task_id: 9,
                  project_id: 3,
                  key: 'DSP-9',
                  title: 'Fix the login bug',
                  project_name: 'Dispatch',
                  project_key: 'DSP',
                  matched_in: 'title',
                },
              ],
            },
          };
        },
      },
    });
    await screen.findByRole('heading', { name: 'My Projects' });

    // Ctrl+K outside form fields opens the custom palette owned by AppLayout.
    fireEvent.keyDown(document, { key: 'k', ctrlKey: true });
    const input = await screen.findByRole('textbox', { name: 'Search tasks' });
    fireEvent.keyDown(input, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    // The shared header trigger opens the same Dispatch palette.
    fireEvent.click(screen.getByRole('button', { name: /^Search/ }));
    const reopened = await screen.findByRole('textbox', { name: 'Search tasks' });
    fireEvent.change(reopened, { target: { value: 'login' } });

    const result = await screen.findByRole('link', { name: /Fix the login bug/ });
    expect(result).toHaveAttribute('href', '/projects/3?task=9');
    expect(searchUrls.some((url) => url.includes('/search?q=login'))).toBe(true);
  });

  it('shows the MFA requirement warning with the grace expiry and setup link', async () => {
    renderAt('/', true, {
      routes: {
        '/auth/mfa': () => ({
          body: {
            enabled: false,
            required: true,
            setup_required: false,
            pending_challenge: false,
            grace_expires_at: '2026-01-15T12:00:00Z',
            recovery_codes_remaining: 0,
          },
        }),
      },
    });

    const warning = await screen.findByText(/Multi-factor authentication is required/);
    expect(warning).toHaveTextContent('Set it up');
    expect(warning.textContent).toMatch(/before .+\./);
    expect(screen.getByRole('link', { name: 'Set it up' })).toHaveAttribute(
      'href',
      '/settings/security',
    );
  });

  it('redirects a session past the MFA grace window to the security page', async () => {
    renderAt('/', true, {
      routes: {
        '/auth/mfa': () => ({
          body: {
            enabled: false,
            required: false,
            setup_required: true,
            pending_challenge: false,
            grace_expires_at: null,
            recovery_codes_remaining: 0,
          },
        }),
        '/auth/sessions': () => ({ body: { items: [] } }),
      },
    });

    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/settings/security?setup=1'),
    );
    expect(await screen.findByRole('heading', { name: 'Security' })).toBeInTheDocument();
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

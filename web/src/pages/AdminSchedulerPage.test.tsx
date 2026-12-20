import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient, type User } from '../api/hooks';
import type { SchedulerJobRead, SchedulerStatusRead } from '../api/types';
import { authRoutes, installFetchStub, makeUser, setCsrfCookie } from '../test/fetchStub';

const admin: User = makeUser({ id: 1, username: 'alice', display_name: 'Alice Admin' });
const member: User = makeUser({
  id: 2,
  username: 'bob',
  display_name: 'Bob Member',
  is_instance_admin: false,
});

const STATUS: SchedulerStatusRead = {
  enabled: true,
  running: true,
  leader: true,
  last_tick_at: '2026-06-15T12:00:00Z',
  pending: 2,
  running_jobs: 1,
  succeeded: 7,
  failed: 3,
  dead_letter: 1,
};

function makeJob(overrides: Partial<SchedulerJobRead> = {}): SchedulerJobRead {
  return {
    id: 1,
    kind: 'task.reminder',
    status: 'dead_letter',
    run_at: '2026-06-15T12:00:00Z',
    payload: { task_id: 5 },
    idempotency_key: 'task.reminder:overdue:5:2026-06-14',
    attempts: 5,
    max_attempts: 5,
    last_error: 'KeyError: task_id',
    locked_at: null,
    locked_by: null,
    finished_at: '2026-06-15T12:01:00Z',
    created_at: '2026-06-15T12:00:00Z',
    updated_at: '2026-06-15T12:01:00Z',
    ...overrides,
  };
}

function renderAtScheduler() {
  return render(
    <MemoryRouter initialEntries={['/scheduler']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

function stubScheduler(
  me: User,
  handlers: {
    status?: () => { body: unknown };
    jobs?: (url: string) => { body: unknown };
    retry?: () => { status?: number; body: unknown };
  } = {},
) {
  return installFetchStub({
    ...authRoutes(() => ({ body: me })),
    '/retry': () => handlers.retry?.() ?? { body: makeJob({ status: 'pending' }) },
    '/admin/scheduler/status': () => handlers.status?.() ?? { body: STATUS },
    '/admin/scheduler/jobs': (_init, url) =>
      handlers.jobs?.(url) ?? { body: { items: [makeJob()] } },
  });
}

describe('AdminSchedulerPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows loop state, counts and jobs to an instance admin', async () => {
    stubScheduler(admin);
    renderAtScheduler();

    expect(await screen.findByRole('heading', { name: 'Scheduler' })).toBeInTheDocument();
    expect((await screen.findAllByText('Dead letter')).length).toBeGreaterThan(0);
    expect(screen.getAllByText('Succeeded').length).toBeGreaterThan(0);
    expect(screen.getByText('7')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Scheduler' })).toBeInTheDocument();
    // One short page: Older is disabled, Newer is already at the start.
    expect(screen.getByRole('button', { name: 'Older' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Newer' })).toBeDisabled();
  });

  it('redirects non-admins and never calls the admin endpoints', async () => {
    const fetchMock = stubScheduler(member);
    renderAtScheduler();

    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/admin/scheduler'))).toBe(
      false,
    );
    expect(screen.queryByRole('link', { name: 'Scheduler' })).not.toBeInTheDocument();
  });

  it('requeues a dead-letter job', async () => {
    const fetchMock = stubScheduler(admin);
    renderAtScheduler();

    fireEvent.click((await screen.findAllByRole('button', { name: 'Retry' }))[0]);
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) =>
            String(url).includes('/admin/scheduler/jobs/1/retry') &&
            (init as RequestInit | undefined)?.method === 'POST',
        ),
      ).toBe(true),
    );
  });

  it('pages older job history with offset', async () => {
    const jobs = Array.from({ length: 100 }, (_value, index) =>
      makeJob({ id: index + 1, status: 'succeeded' }),
    );
    let requested = '';
    stubScheduler(admin, {
      jobs: (url) => {
        requested = url;
        return { body: { items: jobs } };
      },
    });
    renderAtScheduler();

    const older = await screen.findByRole('button', { name: 'Older' });
    await waitFor(() => expect(older).toBeEnabled());
    fireEvent.click(older);
    await waitFor(() => expect(requested).toContain('offset=100'));
  });
});

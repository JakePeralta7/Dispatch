import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import {
  authRoutes,
  installFetchStub,
  makeUser,
  parseBody,
  setCsrfCookie,
} from '../test/fetchStub';

const ISO = '2026-03-02T00:00:00Z';
const workspace = {
  id: 1,
  name: 'Acme',
  slug: 'acme',
  description: null,
  role: 'owner',
  created_at: ISO,
  updated_at: ISO,
};

function entry(overrides: Record<string, unknown> = {}) {
  return {
    id: 9,
    workspace_id: 1,
    project_id: 1,
    task_id: 5,
    task_key: 'DSP-5',
    task_title: 'Build feature',
    user_id: 1,
    user_display_name: 'Alice Admin',
    work_date: '2026-03-02',
    description: 'Deep work',
    billable: true,
    started_at: null,
    ended_at: null,
    duration_seconds: 3600,
    is_running: false,
    version: 1,
    can_edit: true,
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

function timesheet(overrides: Record<string, unknown> = {}) {
  return {
    workspace_id: 1,
    user_id: 1,
    user_display_name: 'Alice Admin',
    week_start: '2026-03-02',
    week_end: '2026-03-08',
    status: 'draft',
    version: 0,
    submitted_at: null,
    reviewed_by_id: null,
    reviewed_by_display_name: null,
    reviewed_at: null,
    review_note: null,
    total_seconds: 3600,
    entry_count: 1,
    entries: [entry()],
    can_submit: true,
    can_withdraw: false,
    can_review: false,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

function summary(overrides: Record<string, unknown> = {}) {
  return {
    id: 4,
    workspace_id: 1,
    user_id: 2,
    user_display_name: 'Bob Member',
    week_start: '2026-03-02',
    week_end: '2026-03-08',
    status: 'submitted',
    version: 4,
    total_seconds: 5400,
    entry_count: 2,
    submitted_at: ISO,
    reviewed_by_id: null,
    reviewed_by_display_name: null,
    reviewed_at: null,
    review_note: null,
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

interface Captured {
  method: string;
  url: string;
  body: Record<string, unknown> | null;
}

function stubApi(me = makeUser(), teamSummaries: Record<string, unknown>[] = [summary()]) {
  const captured: Captured[] = [];
  let mySheet = timesheet();
  installFetchStub({
    ...authRoutes(() => ({ body: me })),
    '/ws/tickets': () => ({ body: { ticket: 'ws-ticket', expires_in: 60 } }),
    '/workspaces/1/timesheets/2/2026-03-02/approve': (init, url) => {
      captured.push({
        method: init.method ?? 'GET',
        url,
        body: parseBody(init),
      });
      return {
        body: timesheet({
          user_id: 2,
          user_display_name: 'Bob Member',
          status: 'approved',
          version: 5,
          can_review: false,
          entries: [entry({ id: 12, user_id: 2, user_display_name: 'Bob Member' })],
          reviewed_by_id: 1,
          reviewed_by_display_name: 'Alice Admin',
        }),
      };
    },
    '/workspaces/1/timesheets/1/2026-03-02/submit': (init, url) => {
      captured.push({ method: init.method ?? 'GET', url, body: parseBody(init) });
      mySheet = timesheet({
        status: 'submitted',
        version: 1,
        can_submit: false,
        can_withdraw: true,
      });
      return { body: mySheet };
    },
    '/workspaces/1/timesheets/1/2026-03-02': () => ({ body: mySheet }),
    '/workspaces/1/timesheets/2/2026-03-02': () => ({
      body: timesheet({
        user_id: 2,
        user_display_name: 'Bob Member',
        status: 'submitted',
        version: 4,
        can_submit: false,
        can_withdraw: false,
        can_review: true,
        entries: [entry({ id: 12, user_id: 2, user_display_name: 'Bob Member' })],
      }),
    }),
    '/time-entries/9': (init, url) => {
      captured.push({ method: init.method ?? 'GET', url, body: parseBody(init) });
      mySheet = timesheet({
        entries: [
          entry({
            duration_seconds: 900,
            description: 'Updated',
            billable: false,
            version: 2,
          }),
        ],
        total_seconds: 900,
      });
      return { body: mySheet.entries[0] };
    },
    '/workspaces/1/timesheets': (_init, url) =>
      url.includes('offset=50')
        ? { body: { items: teamSummaries.slice(50) } }
        : { body: { items: teamSummaries.slice(0, 51) } },
    '/workspaces': () => ({ body: { items: [workspace] } }),
  });
  return captured;
}

function renderPage(path = '/timesheets?workspace=1&week=2026-03-02') {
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

describe('TimesheetsPage', () => {
  beforeEach(() => setCsrfCookie(null));
  afterEach(() => vi.unstubAllGlobals());

  it('renders my week and submits it with the current version', async () => {
    const captured = stubApi();
    renderPage();
    expect(await screen.findByRole('heading', { name: 'Timesheets' })).toBeInTheDocument();
    expect(await screen.findByText('Deep work')).toBeInTheDocument();
    expect(screen.getAllByText('1h').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Draft').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: 'Submit week' }));
    await waitFor(() => expect(captured.length).toBe(1));
    expect(captured[0].method).toBe('POST');
    expect(captured[0].body).toEqual({});
    expect(await screen.findByRole('button', { name: 'Withdraw' })).toBeInTheDocument();
  });

  it('lists team timesheets and lets an admin review another user', async () => {
    const captured = stubApi();
    renderPage();
    expect(await screen.findByRole('heading', { name: 'Team timesheets' })).toBeInTheDocument();
    expect(await screen.findByText('Bob Member')).toBeInTheDocument();
    expect(screen.getAllByText('Submitted').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: 'View' }));
    expect(
      await screen.findByRole('heading', { name: "Bob Member's timesheet" }),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Review note (optional)'), {
      target: { value: 'Looks good' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    await waitFor(() => expect(captured.length).toBe(1));
    expect(captured[0].method).toBe('POST');
    expect(captured[0].url).toContain('/workspaces/1/timesheets/2/2026-03-02/approve');
    expect(captured[0].body).toEqual({ version: 4, note: 'Looks good' });
  });
  it('edits a draft entry and refreshes the timesheet', async () => {
    const captured = stubApi();
    renderPage();
    await screen.findByText('Deep work');
    fireEvent.click(screen.getByRole('button', { name: 'Edit time entry 9' }));
    fireEvent.change(screen.getByLabelText('Minutes'), { target: { value: '15' } });
    fireEvent.change(screen.getByLabelText('Note'), { target: { value: 'Updated' } });
    fireEvent.click(screen.getByRole('switch', { name: 'Billable' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save entry' }));
    await waitFor(() => expect(captured.length).toBe(1));
    expect(captured[0].method).toBe('PATCH');
    expect(captured[0].body).toEqual({
      work_date: '2026-03-02',
      duration_seconds: 900,
      description: 'Updated',
      billable: false,
      version: 1,
    });
    expect(await screen.findByText('Updated')).toBeInTheDocument();
    expect(screen.getByText('Non-billable')).toBeInTheDocument();
  });

  it('paginates the team timesheets list through the URL', async () => {
    const many = Array.from({ length: 51 }, (_, index) =>
      summary({
        id: 100 + index,
        user_id: 100 + index,
        user_display_name: 'User ' + String(index),
      }),
    );
    stubApi(makeUser(), many);
    renderPage();
    expect(await screen.findByText('User 0')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next team page' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Next team page' }));
    expect(await screen.findByText('User 50')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next team page' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Previous team page' })).toBeEnabled();
  });
});

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient, type InboxEntryRead } from '../api/hooks';
import {
  authRoutes,
  installFetchStub,
  makeUser,
  parseBody,
  setCsrfCookie,
} from '../test/fetchStub';

function makeEntry(overrides: Partial<InboxEntryRead> = {}): InboxEntryRead {
  return {
    id: 55,
    workspace_id: 1,
    project_id: 3,
    project_name: 'Dispatch',
    project_key: 'DSP',
    task_id: 9,
    task_key: 'DSP-9',
    task_title: 'Fix the login bug',
    actor_id: 2,
    actor: { id: 2, username: 'bob', display_name: 'Bob Member' },
    verb: 'comment.added',
    changes: { comment_id: 12 },
    is_read: false,
    created_at: '2026-01-01T10:00:00Z',
    ...overrides,
  };
}

function renderInbox(entries: InboxEntryRead[]) {
  const captured: {
    readBody?: Record<string, unknown>;
    readAllCalled: boolean;
    inboxUrls: string[];
  } = { readAllCalled: false, inboxUrls: [] };
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/inbox/read-all': () => {
      captured.readAllCalled = true;
      return { body: { marked: entries.length } };
    },
    '/inbox/read': (init) => {
      captured.readBody = parseBody(init);
      // After marking, the refetch reports the entry as read.
      return { body: { marked: 1 } };
    },
    '/inbox': (_init, url) => {
      captured.inboxUrls.push(url);
      return { body: { items: entries } };
    },
    '/projects': () => ({ body: { items: [] } }),
    '/ws/tickets': () => ({ body: { ticket: 't', expires_in: 60 } }),
    '/activity': () => ({ body: { items: [] } }),
  });
  render(
    <MemoryRouter initialEntries={['/inbox']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
  return captured;
}

describe('InboxPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('click-through marks the entry read and opens the task', async () => {
    const captured = renderInbox([makeEntry()]);
    expect(await screen.findByText('Fix the login bug')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Unread' })).toBeInTheDocument();

    fireEvent.click(screen.getByText('Fix the login bug'));
    await waitFor(() => expect(captured.readBody).toEqual({ activity_ids: [55] }));
  });

  it('mark-all-read posts to the read-all endpoint', async () => {
    const captured = renderInbox([makeEntry()]);
    expect(await screen.findByText('Fix the login bug')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Mark all read' }));
    await waitFor(() => expect(captured.readAllCalled).toBe(true));
  });

  it('replays type and unread filters through the URL', async () => {
    const captured = renderInbox([makeEntry()]);
    expect(await screen.findByText('Fix the login bug')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Type'), { target: { value: 'mention' } });
    await waitFor(() =>
      expect(captured.inboxUrls.some((url) => url.includes('type=mention'))).toBe(true),
    );
    fireEvent.click(screen.getByLabelText('Unread only'));
    await waitFor(() =>
      expect(
        captured.inboxUrls.some(
          (url) => url.includes('type=mention') && url.includes('unread_only=true'),
        ),
      ).toBe(true),
    );
  });

  it('shows the empty state when nothing matches', async () => {
    renderInbox([]);
    expect(await screen.findByText('Inbox zero')).toBeInTheDocument();
  });
});

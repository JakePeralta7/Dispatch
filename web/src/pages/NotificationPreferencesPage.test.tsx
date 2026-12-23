import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../api/hooks';
import {
  authRoutes,
  installFetchStub,
  makeUser,
  parseBody,
  setCsrfCookie,
} from '../test/fetchStub';
import { NotificationPreferencesPage } from './NotificationPreferencesPage';

function renderPage() {
  const captured: {
    putBody?: Record<string, unknown>;
    muteBody?: Record<string, unknown>;
    deleted?: number;
  } = {};
  let muted: {
    id: number;
    project_id: number | null;
    project_name: string | null;
    task_id: number | null;
    task_key: string | null;
    task_title: string | null;
    created_at: string;
  }[] = [];
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/notification-preferences': (init) => {
      if (init.method === 'PUT') {
        captured.putBody = parseBody(init);
        return {
          body: {
            in_app_enabled: false,
            email_enabled: true,
            push_enabled: false,
            digest_cadence: 'daily',
            digest_hour: 8,
            timezone: 'UTC',
            version: 2,
          },
        };
      }
      return {
        body: {
          in_app_enabled: true,
          email_enabled: true,
          push_enabled: true,
          digest_cadence: 'daily',
          digest_hour: 8,
          timezone: 'UTC',
          version: 1,
        },
      };
    },
    '/push/config': () => ({ body: { enabled: false, public_key: null } }),
    '/push/subscriptions': () => ({ body: { items: [] } }),
    '/notification-mutes/7': (init) => {
      if (init.method === 'DELETE') {
        captured.deleted = 7;
        muted = [];
      }
      return { body: {} };
    },
    '/notification-mutes': (init) => {
      if (init.method === 'POST') {
        captured.muteBody = parseBody(init);
        muted = [
          {
            id: 7,
            project_id: 3,
            project_name: 'Alpha',
            task_id: null,
            task_key: null,
            task_title: null,
            created_at: '2026-01-01T00:00:00Z',
          },
        ];
        return { body: muted[0] };
      }
      if (init.method === 'DELETE') muted = [];
      return { body: { items: muted } };
    },
    '/projects': () => ({ body: { items: [{ id: 3, name: 'Alpha' }] } }),
  });
  render(
    <MemoryRouter>
      <QueryClientProvider client={createQueryClient()}>
        <NotificationPreferencesPage />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return captured;
}

describe('NotificationPreferencesPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('saves versioned routing changes', async () => {
    const captured = renderPage();
    expect(await screen.findByText('Delivery')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('In-app notifications'));
    fireEvent.click(screen.getByRole('switch', { name: 'Push notifications' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save preferences' }));
    await waitFor(() =>
      expect(captured.putBody).toMatchObject({
        expected_version: 1,
        in_app_enabled: false,
        push_enabled: false,
      }),
    );
  });

  it('mutes and unmutes a project', async () => {
    const captured = renderPage();
    expect(await screen.findByText('Muted projects and tasks')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Mute a project'), { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mute project' }));
    await waitFor(() => expect(captured.muteBody).toEqual({ project_id: 3 }));
    fireEvent.click(await screen.findByRole('button', { name: 'Unmute' }));
    await waitFor(() => expect(captured.deleted).toBe(7));
  });
});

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

const PROJECT = {
  id: 1,
  workspace_id: 2,
  name: 'Hooks',
  slug: 'hooks',
  key_prefix: 'HOK',
  description: null,
  is_archived: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  role: 'owner',
};

const WEBHOOK = {
  id: 4,
  project_id: 1,
  url: 'https://hooks.example.com/dispatch',
  event_types: ['task.created', 'comment.created'],
  is_active: true,
  secret_set: true,
  created_by_id: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function renderPage(project: typeof PROJECT = PROJECT) {
  const captured: { createBody?: Record<string, unknown>; webhookCalls: number } = {
    webhookCalls: 0,
  };
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/projects/1/webhooks': (init) => {
      captured.webhookCalls += 1;
      if ((init.method ?? 'GET') === 'POST') {
        captured.createBody = parseBody(init);
        return {
          status: 201,
          body: { ...WEBHOOK, id: 9, secret: 'whsec_once_only' },
        };
      }
      return { body: { items: [WEBHOOK] } };
    },
    '/projects/1': () => ({ body: project }),
  });
  render(
    <MemoryRouter initialEntries={['/projects/1/webhooks']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
  return captured;
}

describe('WebhooksPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('lists subscriptions and shows a new secret exactly once', async () => {
    const captured = renderPage();
    expect(await screen.findByText(WEBHOOK.url)).toBeInTheDocument();
    expect(screen.getAllByText('task.created').length).toBeGreaterThan(0);

    fireEvent.change(screen.getByLabelText('Endpoint URL'), {
      target: { value: 'https://hooks.example.com/new' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add webhook' }));

    expect(await screen.findByText('whsec_once_only')).toBeInTheDocument();
    expect(captured.createBody).toMatchObject({
      url: 'https://hooks.example.com/new',
      is_active: true,
      event_types: ['task.created', 'task.updated', 'comment.created'],
    });

    fireEvent.click(screen.getByRole('button', { name: /saved it/ }));
    await waitFor(() => {
      expect(screen.queryByText('whsec_once_only')).not.toBeInTheDocument();
    });
  });

  it('does not query webhooks for a viewer', async () => {
    const captured = renderPage({ ...PROJECT, role: 'viewer' });
    expect(
      await screen.findByText(/Project admins and owners manage webhooks/),
    ).toBeInTheDocument();
    expect(captured.webhookCalls).toBe(0);
  });
});

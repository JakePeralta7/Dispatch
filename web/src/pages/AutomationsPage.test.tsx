import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import { authRoutes, installFetchStub, makeUser, setCsrfCookie } from '../test/fetchStub';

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

const RULE = {
  id: 5,
  workspace_id: 2,
  project_id: 1,
  name: 'Escalate urgent',
  description: 'Raise priority when a high-priority task is created.',
  trigger: 'task.created',
  trigger_config: {},
  conditions: {
    match: 'all',
    items: [{ field: 'priority', op: 'eq', value: 'high' }],
  },
  actions: [{ type: 'set_priority', priority: 'urgent' }],
  is_enabled: true,
  run_as_user_id: null,
  created_by_id: 1,
  updated_by_id: 1,
  version: 1,
  position: 1,
  last_triggered_at: null,
  last_run_at: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function renderPage() {
  const captured = { runsCalls: 0 };
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/projects/1/automation-rules': () => ({ body: { items: [RULE] } }),
    '/automation-rules/5/runs': () => {
      captured.runsCalls += 1;
      return { body: { items: [] } };
    },
    '/projects/1': () => ({ body: PROJECT }),
  });
  const rendered = render(
    <MemoryRouter initialEntries={['/projects/1/automations']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
  return { captured, container: rendered.container };
}

describe('AutomationsPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('lists rules and opens the run log', async () => {
    const { captured } = renderPage();
    expect(await screen.findByText('Escalate urgent')).toBeInTheDocument();
    expect(screen.getByText('Enabled')).toBeInTheDocument();
    expect(screen.getByText('Project rule')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Run log/ }));
    expect(await screen.findByText('No runs yet')).toBeInTheDocument();
    expect(captured.runsCalls).toBe(1);
  });

  it('has no serious axe violations', async () => {
    const { container } = renderPage();
    await screen.findByText('Escalate urgent');
    await expectNoSeriousAxeViolations(container);
  });
});

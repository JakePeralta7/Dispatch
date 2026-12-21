import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import { authRoutes, installFetchStub, makeUser, setCsrfCookie } from '../test/fetchStub';

const ISO = '2026-01-01T00:00:00Z';
const workspace = {
  id: 1,
  name: 'Acme',
  slug: 'acme',
  description: null,
  role: 'owner',
  created_at: ISO,
  updated_at: ISO,
};
const objective = {
  id: 5,
  workspace_id: 1,
  title: 'Retention',
  description: null,
  kind: 'objective',
  parent_goal_id: null,
  owner_id: 1,
  owner_display_name: 'Alice Admin',
  status: 'on_track',
  progress_mode: 'projects',
  progress: 40,
  progress_total: 5,
  progress_completed: 2,
  linked_project_count: 1,
  linked_task_count: 0,
  can_write: true,
  version: 1,
  created_at: ISO,
  updated_at: ISO,
};
const keyResult = {
  ...objective,
  id: 6,
  title: 'NRR 110%',
  kind: 'key_result',
  parent_goal_id: 5,
  progress_mode: 'manual',
  progress: 60,
  progress_total: 0,
  progress_completed: 0,
  linked_project_count: 0,
};
const portfolio = {
  id: 4,
  workspace_id: 1,
  name: 'Core',
  description: null,
  owner_id: 1,
  owner_display_name: 'Alice Admin',
  health: 'at_risk',
  project_count: 1,
  task_count: 4,
  completed_tasks: 1,
  open_tasks: 3,
  overdue_tasks: 1,
  completion_percent: 25,
  can_write: true,
  version: 1,
  created_at: ISO,
  updated_at: ISO,
};

function stubStrategy() {
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/ws/tickets': () => ({ body: { ticket: 'ticket', expires_in: 60 } }),
    '/workspaces/1/strategy-map': () => ({
      body: {
        workspace_id: 1,
        goals: [objective, keyResult],
        portfolios: [portfolio],
        generated_at: ISO,
      },
    }),
    '/workspaces': () => ({ body: { items: [workspace] } }),
  });
}

function renderPage() {
  render(
    <MemoryRouter initialEntries={['/strategy']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('StrategyMapPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows objectives, nested key results and portfolio health', async () => {
    stubStrategy();
    renderPage();
    expect(await screen.findByRole('heading', { name: 'Strategy map' })).toBeInTheDocument();
    expect(await screen.findByText('Retention')).toBeInTheDocument();
    expect(screen.getByText('NRR 110%')).toBeInTheDocument();
    expect(screen.getByText('Core')).toBeInTheDocument();
    expect(screen.getByText(/At risk/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Manage goals/ })).toHaveAttribute('href', '/goals');
  });
});

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
const project = {
  id: 1,
  workspace_id: 1,
  name: 'Ops',
  slug: 'ops',
  key_prefix: 'OPS',
  description: null,
  is_archived: false,
  dependency_enforcement: 'warn',
  role: 'owner',
  created_at: ISO,
  updated_at: ISO,
};
const portfolio = {
  id: 4,
  workspace_id: 1,
  name: 'Core',
  description: 'Top bets',
  owner_id: 1,
  owner_display_name: 'Alice Admin',
  health: 'on_track',
  project_count: 1,
  task_count: 4,
  completed_tasks: 3,
  open_tasks: 1,
  overdue_tasks: 0,
  completion_percent: 75,
  can_write: true,
  version: 1,
  created_at: ISO,
  updated_at: ISO,
};
const detail = {
  ...portfolio,
  projects: [
    {
      id: 1,
      name: 'Ops',
      slug: 'ops',
      key_prefix: 'OPS',
      is_archived: false,
      task_count: 4,
      completed_tasks: 3,
      open_tasks: 1,
      overdue_tasks: 0,
      completion_percent: 75,
      health: 'on_track',
    },
  ],
};

function stubPortfolios() {
  const captured = {
    creates: [] as Record<string, unknown>[],
    patches: [] as Record<string, unknown>[],
    deletes: 0,
    unlinks: [] as string[],
  };
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/ws/tickets': () => ({ body: { ticket: 'ticket', expires_in: 60 } }),
    '/portfolios/4/projects/1': (init) => {
      captured.unlinks.push(init.method ?? 'GET');
      return { status: 204 };
    },
    '/portfolios/4': (init) => {
      if (init.method === 'PATCH') {
        captured.patches.push(parseBody(init));
        return { body: { ...detail, name: 'Core 2027', version: 2 } };
      }
      if (init.method === 'DELETE') {
        captured.deletes += 1;
        return { status: 204 };
      }
      return { body: detail };
    },
    '/portfolios/': (init) => {
      if (init.method === 'DELETE') {
        captured.deletes += 1;
        return { status: 204 };
      }
      return { body: { ...detail, id: 5 } };
    },
    '/workspaces/1/portfolios': (init) => {
      if (init.method === 'POST') {
        const body = parseBody(init);
        captured.creates.push(body);
        return { status: 201, body: { ...detail, ...body, id: 5, name: String(body.name) } };
      }
      return { body: { items: [portfolio] } };
    },
    '/workspaces': () => ({ body: { items: [workspace] } }),
    '/projects': () => ({ body: { items: [project] } }),
    '/workspaces/1/members': () => ({ body: { items: [] } }),
  });
  return captured;
}

function renderPage(path = '/portfolios') {
  render(
    <MemoryRouter initialEntries={[path]}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('PortfoliosPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('lists portfolios with health and opens project rollups', async () => {
    stubPortfolios();
    renderPage();
    expect(await screen.findByRole('heading', { name: 'Portfolios' })).toBeInTheDocument();
    expect(await screen.findByText('Core')).toBeInTheDocument();
    expect(screen.getAllByText('On track').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: 'Details for Core' }));
    expect(await screen.findByText('Ops')).toBeInTheDocument();
    expect(screen.getByText((text) => text.includes('3/4 done'))).toBeInTheDocument();
  });

  it('restores the selected portfolio from the URL', async () => {
    stubPortfolios();
    renderPage('/portfolios?workspace=1&portfolio=4');
    expect(await screen.findByRole('heading', { name: 'Portfolios' })).toBeInTheDocument();
    expect(await screen.findByText('Ops', { exact: true })).toBeInTheDocument();
  });

  it('creates a portfolio with selected projects', async () => {
    const captured = stubPortfolios();
    renderPage();
    await screen.findByText('Core');
    fireEvent.click(screen.getByRole('button', { name: /New portfolio/ }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), {
      target: { value: 'Growth' },
    });
    fireEvent.click(within(dialog).getByLabelText('Ops'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create portfolio' }));
    await waitFor(() => expect(captured.creates).toHaveLength(1));
    expect(captured.creates[0]).toMatchObject({ name: 'Growth', project_ids: [1] });
  });

  it('edits, unlinks and deletes a portfolio', async () => {
    const captured = stubPortfolios();
    renderPage();
    await screen.findByText('Core');
    fireEvent.click(screen.getByRole('button', { name: 'Details for Core' }));
    await screen.findByText('Ops');
    fireEvent.click(screen.getByRole('button', { name: /Edit portfolio/ }));
    let dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Name'), {
      target: { value: 'Core 2027' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save portfolio' }));
    await waitFor(() => expect(captured.patches).toHaveLength(1));
    expect(captured.patches[0]).toMatchObject({ name: 'Core 2027', version: 1 });

    fireEvent.click(screen.getByRole('button', { name: 'Unlink project Ops' }));
    await waitFor(() => expect(captured.unlinks).toContain('DELETE'));
    fireEvent.click(screen.getByRole('button', { name: /Delete portfolio/ }));
    dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete portfolio' }));
    await waitFor(() => expect(captured.deletes).toBe(1));
  });
});

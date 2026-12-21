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
const objective = {
  id: 5,
  workspace_id: 1,
  title: 'Retention',
  description: 'Keep customers',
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
  description: null,
  kind: 'key_result',
  parent_goal_id: 5,
  progress_mode: 'manual',
  progress: 60,
  progress_total: 0,
  progress_completed: 0,
  linked_project_count: 0,
};
const detail = {
  ...objective,
  linked_projects: [
    {
      id: 1,
      name: 'Ops',
      slug: 'ops',
      key_prefix: 'OPS',
      is_archived: false,
      task_count: 5,
      completed_tasks: 2,
      open_tasks: 3,
      overdue_tasks: 1,
      completion_percent: 40,
      health: 'at_risk',
    },
  ],
  linked_tasks: [
    {
      id: 9,
      key: 'OPS-9',
      title: 'Ship v1',
      project_id: 1,
      project_name: 'Ops',
      status_name: 'Todo',
      completed: false,
      due_date: null,
    },
  ],
};

function stubGoals() {
  const captured = {
    creates: [] as Record<string, unknown>[],
    patches: [] as Record<string, unknown>[],
    deletes: 0,
    unlinks: [] as string[],
  };
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/ws/tickets': () => ({ body: { ticket: 'ticket', expires_in: 60 } }),
    '/goals/5/projects/1': (init) => {
      captured.unlinks.push(init.method ?? 'GET');
      return { status: 204 };
    },
    '/goals/5': (init) => {
      if (init.method === 'PATCH') {
        captured.patches.push(parseBody(init));
        return { body: { ...detail, title: 'Renamed retention', version: 2 } };
      }
      if (init.method === 'DELETE') {
        captured.deletes += 1;
        return { status: 204 };
      }
      return { body: detail };
    },
    '/goals/': (init) => {
      if (init.method === 'DELETE') {
        captured.deletes += 1;
        return { status: 204 };
      }
      return { body: { ...detail, id: 7 } };
    },
    '/workspaces/1/goals': (init) => {
      if (init.method === 'POST') {
        const body = parseBody(init);
        captured.creates.push(body);
        return {
          status: 201,
          body: { ...detail, ...body, id: 7, title: String(body.title) },
        };
      }
      return { body: { items: [objective, keyResult] } };
    },
    '/workspaces': () => ({ body: { items: [workspace] } }),
    '/projects': () => ({ body: { items: [project] } }),
    '/workspaces/1/members': () => ({ body: { items: [] } }),
  });
  return captured;
}

function renderPage() {
  render(
    <MemoryRouter initialEntries={['/goals']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('GoalsPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('lists objectives with their key results and opens linked details', async () => {
    stubGoals();
    renderPage();
    expect(await screen.findByRole('heading', { name: 'Goals & OKRs' })).toBeInTheDocument();
    expect(await screen.findByText('Retention')).toBeInTheDocument();
    expect(screen.getByText('NRR 110%')).toBeInTheDocument();
    expect(screen.getAllByText(/2 of 5 task/).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: 'Details for Retention' }));
    expect(await screen.findByText('Ship v1')).toBeInTheDocument();
    expect(screen.getByText('OPS-9')).toBeInTheDocument();
  });

  it('creates a goal with linked projects', async () => {
    const captured = stubGoals();
    renderPage();
    await screen.findByText('Retention');
    fireEvent.click(screen.getByRole('button', { name: /New goal/ }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Title'), {
      target: { value: 'Expansion' },
    });
    fireEvent.click(within(dialog).getByLabelText('Ops'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create goal' }));
    await waitFor(() => expect(captured.creates).toHaveLength(1));
    expect(captured.creates[0]).toMatchObject({
      title: 'Expansion',
      kind: 'objective',
      progress_mode: 'manual',
      project_ids: [1],
    });
  });

  it('edits and deletes a goal with versioned writes', async () => {
    const captured = stubGoals();
    renderPage();
    await screen.findByText('Retention');
    fireEvent.click(screen.getByRole('button', { name: 'Details for Retention' }));
    await screen.findByText('Ship v1');
    fireEvent.click(screen.getByRole('button', { name: /Edit goal/ }));
    let dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Title'), {
      target: { value: 'Renamed retention' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save goal' }));
    await waitFor(() => expect(captured.patches).toHaveLength(1));
    expect(captured.patches[0]).toMatchObject({ title: 'Renamed retention', version: 1 });

    fireEvent.click(screen.getByRole('button', { name: /Delete goal/ }));
    dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete goal' }));
    await waitFor(() => expect(captured.deletes).toBe(1));
  });

  it('unlinks a visible project from the goal detail', async () => {
    const captured = stubGoals();
    renderPage();
    await screen.findByText('Retention');
    fireEvent.click(screen.getByRole('button', { name: 'Details for Retention' }));
    await screen.findByText('Ship v1');
    fireEvent.click(screen.getByRole('button', { name: 'Unlink project Ops' }));
    await waitFor(() => expect(captured.unlinks).toContain('DELETE'));
  });
});

import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../api/hooks';
import { installFetchStub, parseBody, setCsrfCookie } from '../test/fetchStub';
import { TemplatesPage } from './TemplatesPage';

const ISO = '2026-01-01T00:00:00Z';

function projectTemplate(overrides: Record<string, unknown> = {}) {
  return {
    id: 2,
    workspace_id: 1,
    source_project_id: 1,
    name: 'Delivery',
    description: 'Ship the thing',
    is_archived: false,
    created_by_id: 1,
    status_count: 3,
    board_count: 1,
    field_count: 1,
    task_count: 4,
    subtask_count: 2,
    relation_count: 1,
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

function taskTemplate(overrides: Record<string, unknown> = {}) {
  return {
    id: 4,
    workspace_id: 1,
    name: 'Incident',
    description: null,
    title: 'Investigate incident',
    description_json: null,
    priority: 'high',
    estimate: null,
    status_name: null,
    custom_fields: null,
    tag_names: ['bug'],
    subtasks: [{ title: 'Reproduce', priority: 'none', description_json: null, estimate: null }],
    is_archived: false,
    created_by_id: 1,
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

function workspace(role = 'member') {
  return {
    id: 1,
    name: 'Acme',
    slug: 'acme',
    description: null,
    role,
    created_at: ISO,
    updated_at: ISO,
  };
}

function renderPage() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={['/workspaces/1/templates']}>
        <ReactRouterUiProvider>
          <Routes>
            <Route path="/workspaces/:workspaceId/templates" element={<TemplatesPage />} />
          </Routes>
        </ReactRouterUiProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

interface StubOptions {
  role?: string;
  projectTemplates?: Record<string, unknown>[];
  taskTemplates?: Record<string, unknown>[];
}

function stubTemplates(options: StubOptions = {}) {
  const captured = { instantiate: [] as Record<string, unknown>[] };
  installFetchStub({
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/workspaces/1/project-templates/2/instantiate': (init) => {
      captured.instantiate.push(parseBody(init));
      return {
        status: 201,
        body: {
          project: {
            id: 12,
            workspace_id: 1,
            name: 'Delivery Copy',
            slug: 'delivery-copy',
            key_prefix: 'DLV',
            description: null,
            is_archived: false,
            role: 'owner',
            created_at: ISO,
            updated_at: ISO,
          },
          counts: {
            statuses: 3,
            boards: 1,
            fields: 0,
            tasks: 0,
            subtasks: 0,
            relations: 0,
            tags_created: 0,
            tags_reused: 0,
            assignees: 0,
          },
          warnings: [],
          task_keys: {},
          replayed: false,
        },
      };
    },
    '/workspaces/1/project-templates': () => ({
      body: { items: options.projectTemplates ?? [projectTemplate()] },
    }),
    '/workspaces/1/task-templates': () => ({
      body: { items: options.taskTemplates ?? [taskTemplate()] },
    }),
    '/workspaces/1/members': () => ({ body: { items: [] } }),
    '/workspaces/1': () => ({ body: workspace(options.role ?? 'member') }),
  });
  return captured;
}

describe('TemplatesPage', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    setCsrfCookie(null);
  });

  it('lists project and task templates with their counts', async () => {
    stubTemplates();
    renderPage();
    expect(await screen.findByText('Delivery')).toBeInTheDocument();
    expect(screen.getByText('4 tasks')).toBeInTheDocument();
    expect(screen.getByText('2 subtasks')).toBeInTheDocument();
    expect(screen.getByText('Incident')).toBeInTheDocument();
    expect(screen.getByText('Investigate incident')).toBeInTheDocument();
  });

  it('instantiates a project from the dialog with the chosen options', async () => {
    const captured = stubTemplates();
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Use template' }));
    const name = await screen.findByLabelText('Project name');
    fireEvent.change(name, { target: { value: 'Delivery Copy' } });
    fireEvent.change(screen.getByLabelText('Start date'), {
      target: { value: '2026-04-01' },
    });
    fireEvent.click(screen.getByLabelText('Skip weekends when shifting dates'));
    fireEvent.click(screen.getByRole('button', { name: 'Create project' }));
    await waitFor(() => expect(captured.instantiate).toHaveLength(1));
    expect(captured.instantiate[0]).toMatchObject({
      name: 'Delivery Copy',
      start_date: '2026-04-01',
      skip_weekends: true,
      assignee_policy: 'drop',
    });
  });

  it('has no serious axe violations', async () => {
    stubTemplates();
    const { container } = renderPage();
    await screen.findByText('Delivery');
    await expectNoSeriousAxeViolations(container);
  });

  it('hides creation and disables instantiation for a workspace viewer', async () => {
    stubTemplates({ role: 'viewer' });
    renderPage();
    expect(await screen.findByText('Delivery')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New task template' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Use template' })).toBeDisabled();
  });
});

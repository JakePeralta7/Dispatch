import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  createQueryClient,
  type ProjectCustomFieldRead,
  type ProjectMemberRead,
  type SavedFilterRead,
  type StatusSummary,
} from '../api/hooks';
import { EMPTY_FILTERS } from '../features/project-filters';
import { installFetchStub, makeUser, setCsrfCookie } from '../test/fetchStub';
import { ProjectFilterBar } from './ProjectFilterBar';

const TODO: StatusSummary = {
  id: 10,
  name: 'Todo',
  color: null,
  position_key: 'a',
  category: 'todo',
  wip_limit: null,
  is_default: true,
};

const MEMBER: ProjectMemberRead = {
  user_id: 9,
  username: 'alice',
  display_name: 'Alice Lee',
  role: 'member',
  created_at: '2026-01-01T00:00:00Z',
};

const PROJECT_FIELD: ProjectCustomFieldRead = {
  project_id: 1,
  field: {
    id: 5,
    workspace_id: 1,
    name: 'Stage',
    field_type: 'single_select',
    description: null,
    options: [
      { id: 'prod', label: 'Production', color: null },
      { id: 'dev', label: 'Dev', color: null },
    ],
    is_archived: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
  is_required: false,
  default_value: null,
  position_key: 'a',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const SAVED: SavedFilterRead = {
  id: 3,
  name: 'My overload',
  project_id: 1,
  criteria: { assignee_id: 'me', status_ids: [10], q: 'login', is_milestone: true },
  layout: 'list',
  sort: null,
  group_by: null,
  visible_columns: [],
  sharing: 'private',
  owner_id: 1,
  owner_display_name: 'Owner',
  is_default: false,
  version: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const SHARED: SavedFilterRead = {
  ...SAVED,
  id: 4,
  name: 'Team view',
  sharing: 'project',
  owner_id: 2,
  owner_display_name: 'Bob Member',
};

describe('ProjectFilterBar saved filters', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('applying a saved filter reparses its criteria into bar state', async () => {
    installFetchStub({
      '/saved-filters': () => ({ body: { items: [SAVED] } }),
      '/tags': () => ({ body: { items: [] } }),
    });
    const onChange = vi.fn();
    render(
      <QueryClientProvider client={createQueryClient()}>
        <ProjectFilterBar
          projectId={1}
          workspaceId={1}
          statuses={[TODO]}
          members={[MEMBER]}
          value={EMPTY_FILTERS}
          onChange={onChange}
        />
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'My overload' }));
    expect(onChange).toHaveBeenCalledWith({
      ...EMPTY_FILTERS,
      statusIds: [10],
      assigneeId: 'me',
      q: 'login',
      milestone: true,
      customFieldFilters: [],
      customFieldEmpty: [],
      customSort: null,
    });
  });

  it('emits the new filter fields from the bar controls', async () => {
    installFetchStub({
      '/saved-filters': () => ({ body: { items: [] } }),
      '/tags': () => ({ body: { items: [] } }),
    });
    const onChange = vi.fn();
    render(
      <QueryClientProvider client={createQueryClient()}>
        <ProjectFilterBar
          projectId={1}
          workspaceId={1}
          statuses={[TODO]}
          members={[MEMBER]}
          value={EMPTY_FILTERS}
          onChange={onChange}
        />
      </QueryClientProvider>,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'High' }));
    expect(onChange).toHaveBeenCalledWith({ ...EMPTY_FILTERS, priority: ['high'] });
    fireEvent.change(screen.getByLabelText('Completion'), { target: { value: 'true' } });
    expect(onChange).toHaveBeenCalledWith({ ...EMPTY_FILTERS, completed: true });
    fireEvent.change(screen.getByLabelText('Milestone'), { target: { value: 'true' } });
    expect(onChange).toHaveBeenCalledWith({ ...EMPTY_FILTERS, milestone: true });
    fireEvent.change(screen.getByLabelText('Creator'), { target: { value: '9' } });
    expect(onChange).toHaveBeenCalledWith({ ...EMPTY_FILTERS, createdById: 9 });
    fireEvent.change(screen.getByLabelText('Due on/after'), {
      target: { value: '2026-01-01' },
    });
    expect(onChange).toHaveBeenCalledWith({ ...EMPTY_FILTERS, dueAfter: '2026-01-01' });
  });

  it('emits server sort changes and clears back to the default order', async () => {
    installFetchStub({
      '/saved-filters': () => ({ body: { items: [] } }),
      '/tags': () => ({ body: { items: [] } }),
    });
    const onSortChange = vi.fn();
    render(
      <QueryClientProvider client={createQueryClient()}>
        <ProjectFilterBar
          projectId={1}
          workspaceId={1}
          statuses={[TODO]}
          members={[MEMBER]}
          value={EMPTY_FILTERS}
          onChange={() => undefined}
          sort={{ field: 'priority', direction: 'desc' }}
          onSortChange={onSortChange}
        />
      </QueryClientProvider>,
    );

    expect(await screen.findByLabelText('Sort by')).toHaveValue('priority');
    expect(screen.getByLabelText('Direction')).toHaveValue('desc');
    fireEvent.change(screen.getByLabelText('Sort by'), { target: { value: 'due_date' } });
    expect(onSortChange).toHaveBeenCalledWith({ field: 'due_date', direction: 'asc' });
    fireEvent.change(screen.getByLabelText('Direction'), { target: { value: 'asc' } });
    expect(onSortChange).toHaveBeenCalledWith({ field: 'priority', direction: 'asc' });
    fireEvent.change(screen.getByLabelText('Sort by'), { target: { value: '' } });
    expect(onSortChange).toHaveBeenCalledWith(null);
  });

  it('encodes per-field values and empty markers into the shared filter state', async () => {
    installFetchStub({
      '/saved-filters': () => ({ body: { items: [] } }),
      '/tags': () => ({ body: { items: [] } }),
    });
    const onChange = vi.fn();
    render(
      <QueryClientProvider client={createQueryClient()}>
        <ProjectFilterBar
          projectId={1}
          workspaceId={1}
          statuses={[TODO]}
          members={[MEMBER]}
          fields={[PROJECT_FIELD]}
          value={EMPTY_FILTERS}
          onChange={onChange}
        />
      </QueryClientProvider>,
    );

    const control = await screen.findByLabelText('Stage');
    fireEvent.change(control, { target: { value: 'prod' } });
    expect(onChange).toHaveBeenLastCalledWith({
      ...EMPTY_FILTERS,
      customFieldFilters: [{ fieldId: 5, value: 'prod' }],
    });

    fireEvent.change(control, { target: { value: '__empty__' } });
    expect(onChange).toHaveBeenLastCalledWith({
      ...EMPTY_FILTERS,
      customFieldEmpty: [5],
    });
  });

  it('only offers delete on views the caller owns', async () => {
    installFetchStub({
      '/auth/me': () => ({ body: makeUser({ id: 1 }) }),
      '/saved-filters': () => ({ body: { items: [SAVED, SHARED] } }),
      '/tags': () => ({ body: { items: [] } }),
    });
    render(
      <QueryClientProvider client={createQueryClient()}>
        <ProjectFilterBar
          projectId={1}
          workspaceId={1}
          statuses={[TODO]}
          members={[MEMBER]}
          value={EMPTY_FILTERS}
          onChange={() => undefined}
        />
      </QueryClientProvider>,
    );
    expect(
      await screen.findByRole('button', { name: 'Delete saved filter My overload' }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Delete saved filter Team view' }),
    ).not.toBeInTheDocument();
  });

  it('has no serious axe violations', async () => {
    installFetchStub({
      '/saved-filters': () => ({ body: { items: [SAVED] } }),
      '/tags': () => ({ body: { items: [] } }),
    });
    const { container } = render(
      <QueryClientProvider client={createQueryClient()}>
        <ProjectFilterBar
          projectId={1}
          workspaceId={1}
          statuses={[TODO]}
          members={[MEMBER]}
          value={EMPTY_FILTERS}
          onChange={() => undefined}
        />
      </QueryClientProvider>,
    );

    expect(await screen.findByRole('button', { name: 'My overload' })).toBeInTheDocument();
    await expectNoSeriousAxeViolations(container);
  });
});

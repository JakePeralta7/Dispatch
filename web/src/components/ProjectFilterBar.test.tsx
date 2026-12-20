import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  createQueryClient,
  type ProjectMemberRead,
  type SavedFilterRead,
  type StatusSummary,
} from '../api/hooks';
import { EMPTY_FILTERS } from '../features/project-filters';
import { installFetchStub, setCsrfCookie } from '../test/fetchStub';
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

const SAVED: SavedFilterRead = {
  id: 3,
  name: 'My overload',
  project_id: 1,
  criteria: { assignee_id: 'me', status_ids: [10], q: 'login' },
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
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

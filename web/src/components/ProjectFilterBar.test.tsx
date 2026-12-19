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
      statusIds: [10],
      statusCategory: null,
      assigneeId: 'me',
      tagIds: [],
      due: null,
      q: 'login',
    });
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

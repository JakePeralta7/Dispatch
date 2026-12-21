import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../../api/hooks';
import { installFetchStub, parseBody, setCsrfCookie } from '../../test/fetchStub';
import { NewTaskDialog } from './NewTaskDialog';

const ISO = '2026-01-01T00:00:00Z';

const TEMPLATE = {
  id: 4,
  workspace_id: 1,
  name: 'Incident',
  description: null,
  title: 'Investigate incident',
  description_json: null,
  priority: 'high',
  estimate: null,
  status_name: 'In Progress',
  custom_fields: null,
  tag_names: [],
  subtasks: [],
  is_archived: false,
  created_by_id: 1,
  created_at: ISO,
  updated_at: ISO,
};

const STATUS = {
  id: 10,
  name: 'Todo',
  color: null,
  position_key: 'a',
  category: 'todo' as const,
  wip_limit: null,
  is_default: true,
};

function renderDialog() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <NewTaskDialog
          projectId={11}
          workspaceId={1}
          boardId={7}
          statuses={[STATUS]}
          members={[]}
          defaultStatusId={10}
          onClose={() => undefined}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('NewTaskDialog templates', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    setCsrfCookie(null);
  });

  it('prefills the title and instantiates the selected template', async () => {
    const captured: Record<string, unknown>[] = [];
    installFetchStub({
      '/auth/csrf': () => {
        setCsrfCookie('test-csrf');
        return { body: { csrf_token: 'test-csrf' } };
      },
      '/projects/11/task-templates/4/instantiate': (init) => {
        captured.push(parseBody(init));
        return {
          status: 201,
          body: { task: { id: 9 }, subtask_ids: [], warnings: [], replayed: false },
        };
      },
      '/workspaces/1/task-templates': () => ({ body: { items: [TEMPLATE] } }),
    });
    renderDialog();
    const picker = await screen.findByLabelText('Task template');
    await waitFor(() => expect(picker).toContainElement(screen.getByText('Incident')));
    fireEvent.change(picker, { target: { value: '4' } });
    expect(screen.getByLabelText('Title')).toHaveValue('Investigate incident');
    fireEvent.click(screen.getByRole('button', { name: 'Create task' }));
    await waitFor(() => expect(captured).toHaveLength(1));
    expect(captured[0]).toMatchObject({
      title: 'Investigate incident',
      status_id: 10,
      board_id: 7,
    });
  });

  it('creates a blank task when no template is selected', async () => {
    const captured: Record<string, unknown>[] = [];
    installFetchStub({
      '/auth/csrf': () => {
        setCsrfCookie('test-csrf');
        return { body: { csrf_token: 'test-csrf' } };
      },
      '/projects/11/tasks': (init) => {
        captured.push(parseBody(init));
        return { status: 201, body: { id: 5 } };
      },
      '/workspaces/1/task-templates': () => ({ body: { items: [TEMPLATE] } }),
    });
    renderDialog();
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Plain task' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create task' }));
    await waitFor(() => expect(captured).toHaveLength(1));
    expect(captured[0]).toMatchObject({ title: 'Plain task', board_id: 7 });
  });
});

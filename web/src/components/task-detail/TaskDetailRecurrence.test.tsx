import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../../api/hooks';
import type { RecurrenceRead, TaskDetailRead } from '../../api/types';
import { errorBody, installFetchStub, parseBody, setCsrfCookie } from '../../test/fetchStub';
import { TaskDetailRecurrence } from './TaskDetailRecurrence';

const TASK = {
  id: 42,
  project_id: 1,
  version: 7,
  reminder_lead_minutes: null,
} as TaskDetailRead;

const RULE: RecurrenceRead = {
  id: 3,
  task_id: 42,
  project_id: 1,
  freq: 'weekly',
  interval: 2,
  weekdays: [1, 3],
  month_days: [],
  until_date: null,
  timezone: 'Europe/Berlin',
  is_active: true,
  rrule: 'FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE',
  version: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function renderForm(onPatch = vi.fn()) {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <TaskDetailRecurrence task={TASK} readOnly={false} onPatch={onPatch} />
    </QueryClientProvider>,
  );
  return onPatch;
}

describe('TaskDetailRecurrence', () => {
  beforeEach(() => setCsrfCookie('test-csrf'));
  afterEach(() => vi.unstubAllGlobals());

  it('creates a structured rule with the task version', async () => {
    let putBody: Record<string, unknown> | undefined;
    installFetchStub({
      '/tasks/42/recurrence': (init) => {
        if ((init.method ?? 'GET') === 'PUT') {
          putBody = parseBody(init);
          return { body: RULE };
        }
        return { status: 404, body: errorBody('not_found', 'Recurrence not found.') };
      },
    });
    renderForm();

    expect(await screen.findByText('This task does not repeat.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Frequency'), { target: { value: 'weekly' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mon' }));
    fireEvent.click(screen.getByRole('button', { name: 'Wed' }));
    fireEvent.change(screen.getByLabelText('Timezone'), {
      target: { value: 'Europe/Berlin' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Set recurrence' }));

    await waitFor(() => expect(putBody).toBeDefined());
    expect(putBody).toMatchObject({
      version: 7,
      freq: 'weekly',
      weekdays: [1, 3],
      timezone: 'Europe/Berlin',
    });
    expect(putBody).not.toHaveProperty('rrule');
  });

  it('saves the reminder lead as a task patch', async () => {
    installFetchStub({
      '/tasks/42/recurrence': () => ({
        status: 404,
        body: errorBody('not_found', 'Recurrence not found.'),
      }),
    });
    const onPatch = renderForm();
    await screen.findByText('This task does not repeat.');
    fireEvent.change(screen.getByLabelText('Due-soon reminder lead (minutes)'), {
      target: { value: '60' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save reminder' }));
    expect(onPatch).toHaveBeenCalledWith({ reminder_lead_minutes: 60 });
  });

  it('removes an existing rule with its version', async () => {
    let deleteUrl = '';
    installFetchStub({
      '/tasks/42/recurrence': (init, url) => {
        const method = init.method ?? 'GET';
        if (method === 'DELETE') {
          deleteUrl = url;
          return { status: 204, body: {} };
        }
        return { body: RULE };
      },
    });
    renderForm();
    expect(await screen.findByText(/Repeats FREQ=WEEKLY/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Remove recurrence' }));
    await waitFor(() => expect(deleteUrl).toContain('version=7'));
    expect(deleteUrl).toContain('/tasks/42/recurrence');
  });
});

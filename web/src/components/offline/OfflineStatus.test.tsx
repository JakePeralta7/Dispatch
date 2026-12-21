import { QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { createQueryClient } from '../../api/hooks';
import { OfflineQueue } from '../../lib/offline/queue';
import { __setOfflineQueueForTests } from '../../lib/offline/queueClient';
import { MemoryQueueStore } from '../../lib/offline/storage';
import { OfflineStatus } from './OfflineStatus';

function setOnline(online: boolean) {
  Object.defineProperty(navigator, 'onLine', { configurable: true, get: () => online });
}

function renderStatus() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <OfflineStatus />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('OfflineStatus', () => {
  let queue: OfflineQueue;

  beforeEach(() => {
    queue = new OfflineQueue({
      store: new MemoryQueueStore(),
      createId: () => 'op-1',
      now: () => 100,
      isOnline: () => navigator.onLine !== false,
    });
    __setOfflineQueueForTests(queue);
    setOnline(true);
  });

  afterEach(() => {
    __setOfflineQueueForTests(null);
    setOnline(true);
  });

  it('renders nothing while online with an empty queue', () => {
    const { container } = renderStatus();
    expect(container).toBeEmptyDOMElement();
  });

  it('shows the offline state and opens the queue panel', async () => {
    setOnline(false);
    await act(async () => {
      await queue.enqueue({
        kind: 'create-task',
        label: 'Create task "Fix login"',
        projectId: 7,
        taskId: null,
        method: 'POST',
        path: '/projects/7/tasks',
        body: { title: 'Fix login' },
        idempotencyKey: 'key-1',
      });
    });

    renderStatus();

    expect(screen.getByText(/You're offline/)).toBeInTheDocument();
    expect(screen.getByText(/1 change waiting to sync/)).toBeInTheDocument();
    await act(async () => {
      screen.getByRole('button', { name: 'View offline changes' }).click();
    });
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    expect(screen.getByText('Create task "Fix login"')).toBeInTheDocument();
    expect(screen.getByText('Pending')).toBeInTheDocument();
  });

  it('reports changes that need attention while online', async () => {
    await act(async () => {
      await queue.enqueue({
        kind: 'update-task',
        label: 'Update title on task #11',
        projectId: 7,
        taskId: 11,
        method: 'PATCH',
        path: '/tasks/11',
        body: { title: 'New', version: 3 },
        expectedVersion: 3,
      });
      await queue.replay(async () => {
        throw Object.assign(new Error('Task changed on the server.'), {
          status: 409,
          code: 'version_conflict',
        });
      });
    });

    renderStatus();

    expect(screen.getByText(/1 change needs attention/)).toBeInTheDocument();
    await act(async () => {
      screen.getByRole('button', { name: 'View offline changes' }).click();
    });
    expect(await screen.findByText(/conflicts with a newer task version/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Use latest version' })).toBeInTheDocument();
  });

  it('cancels a queued change from the panel', async () => {
    setOnline(false);
    await act(async () => {
      await queue.enqueue({
        kind: 'comment',
        label: 'Comment on task #11',
        projectId: 7,
        taskId: 11,
        method: 'POST',
        path: '/tasks/11/comments',
        body: { body_json: null },
      });
    });
    renderStatus();
    await act(async () => {
      screen.getByRole('button', { name: 'View offline changes' }).click();
    });

    await act(async () => {
      screen.getByRole('button', { name: 'Cancel' }).click();
    });

    await waitFor(() => {
      expect(screen.queryByText('Comment on task #11')).not.toBeInTheDocument();
    });
    expect(queue.getSnapshot().total).toBe(0);
  });
});

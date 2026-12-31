import { QueryClientProvider } from '@tanstack/react-query';
import { act, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../../api/hooks';
import { OfflineQueue } from '../../lib/offline/queue';
import { __setOfflineQueueForTests } from '../../lib/offline/queueClient';
import { MemoryQueueStore } from '../../lib/offline/storage';
import { OfflineSyncOwner } from './OfflineSyncOwner';

function setOnline(online: boolean) {
  Object.defineProperty(navigator, 'onLine', { configurable: true, get: () => online });
}

function renderOwner() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <OfflineSyncOwner />
    </QueryClientProvider>,
  );
}

describe('OfflineSyncOwner', () => {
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
    vi.restoreAllMocks();
  });

  it('mounts independently and replays queued work on reconnect without the banner', async () => {
    setOnline(false);
    await act(async () => {
      await queue.enqueue({
        kind: 'create-task',
        label: 'Create task "Offline"',
        projectId: 7,
        taskId: null,
        method: 'POST',
        path: '/projects/7/tasks',
        body: { title: 'Offline' },
        idempotencyKey: 'key-1',
      });
    });

    const replay = vi.spyOn(queue, 'replay').mockResolvedValue({
      attempted: 1,
      succeeded: 1,
      conflicts: 0,
      failed: 0,
      retried: 0,
      stoppedOffline: false,
    });

    renderOwner();

    // Simulate reconnect: owner should trigger replay even without the banner mounted.
    setOnline(true);
    await act(async () => {
      window.dispatchEvent(new Event('online'));
    });

    await waitFor(() => {
      expect(replay).toHaveBeenCalled();
    });
  });
});

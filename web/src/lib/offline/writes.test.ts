import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { OfflineQueue } from './queue';
import { __setOfflineQueueForTests } from './queueClient';
import { MemoryQueueStore } from './storage';
import { isQueuedWrite, runOrQueue } from './writes';

function setOnline(online: boolean) {
  Object.defineProperty(navigator, 'onLine', { configurable: true, get: () => online });
}

describe('runOrQueue', () => {
  let queue: OfflineQueue;

  beforeEach(() => {
    queue = new OfflineQueue({
      store: new MemoryQueueStore(),
      createId: () => 'op-1',
      now: () => 100,
      isOnline: () => navigator.onLine !== false,
    });
    __setOfflineQueueForTests(queue);
  });

  afterEach(() => {
    __setOfflineQueueForTests(null);
    setOnline(true);
  });

  it('runs the request when online', async () => {
    setOnline(true);
    const request = vi.fn(async () => 'live');

    const result = await runOrQueue({
      request,
      queue: () => ({
        kind: 'comment',
        label: 'x',
        projectId: 1,
        taskId: 2,
        method: 'POST',
        path: '/tasks/2/comments',
        body: {},
      }),
    });

    expect(result).toBe('live');
    expect(queue.getSnapshot().total).toBe(0);
  });

  it('queues instead of requesting while offline', async () => {
    setOnline(false);
    const request = vi.fn(async () => 'live');

    const result = await runOrQueue({
      request,
      queue: () => ({
        kind: 'comment',
        label: 'Comment on task #2',
        projectId: 1,
        taskId: 2,
        method: 'POST',
        path: '/tasks/2/comments',
        body: { body_json: null },
      }),
    });

    expect(isQueuedWrite(result)).toBe(true);
    expect(request).not.toHaveBeenCalled();
    expect(queue.getSnapshot().pending).toBe(1);
  });

  it('queues after a network failure', async () => {
    setOnline(true);

    const result = await runOrQueue({
      request: async () => {
        throw Object.assign(new Error('Failed to fetch'), { status: 0, code: 'network_error' });
      },
      queue: () => ({
        kind: 'comment',
        label: 'Comment on task #2',
        projectId: 1,
        taskId: 2,
        method: 'POST',
        path: '/tasks/2/comments',
        body: {},
      }),
    });

    expect(isQueuedWrite(result)).toBe(true);
    expect(queue.getSnapshot().pending).toBe(1);
  });

  it('refuses to queue when the offline identity is not verified (read-only)', async () => {
    setOnline(false);
    const request = vi.fn(async () => 'live');

    await expect(
      runOrQueue({
        request,
        queue: () => ({
          kind: 'create-task',
          label: 'Create task "x"',
          projectId: 1,
          taskId: null,
          method: 'POST',
          path: '/projects/1/tasks',
          body: { title: 'x' },
          idempotencyKey: 'key-1',
        }),
        allowQueue: false,
      }),
    ).rejects.toThrow(/Reconnect to make changes/);

    expect(request).not.toHaveBeenCalled();
    expect(queue.getSnapshot().total).toBe(0);
  });

  it('propagates non-network failures (a 409 still reaches the conflict UI)', async () => {
    setOnline(true);
    const conflict = Object.assign(new Error('version conflict'), { status: 409 });

    await expect(
      runOrQueue({
        request: async () => {
          throw conflict;
        },
        queue: () => ({
          kind: 'update-task',
          label: 'x',
          projectId: 1,
          taskId: 2,
          method: 'PATCH',
          path: '/tasks/2',
          body: {},
        }),
      }),
    ).rejects.toBe(conflict);
    expect(queue.getSnapshot().total).toBe(0);
  });
});

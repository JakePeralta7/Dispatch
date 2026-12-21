import { describe, expect, it, vi } from 'vitest';
import {
  currentVersionFromError,
  isNetworkError,
  isRetryableError,
  isVersionConflict,
  OfflineQueue,
  queuedLabelForStatus,
} from './queue';
import { MemoryQueueStore } from './storage';
import type { QueuedOperation, QueueOperationInput } from './types';

const CREATE: QueueOperationInput = {
  kind: 'create-task',
  label: 'Create task "Fix login"',
  projectId: 7,
  taskId: null,
  method: 'POST',
  path: '/projects/7/tasks',
  body: { title: 'Fix login' },
  idempotencyKey: 'key-1',
};

const COMMENT: QueueOperationInput = {
  kind: 'comment',
  label: 'Comment on task #11',
  projectId: 7,
  taskId: 11,
  method: 'POST',
  path: '/tasks/11/comments',
  body: { body_json: { root: {} } },
};

const UPDATE: QueueOperationInput = {
  kind: 'update-task',
  label: 'Update title on task #11',
  projectId: 7,
  taskId: 11,
  method: 'PATCH',
  path: '/tasks/11',
  body: { title: 'First', version: 5 },
  expectedVersion: 5,
};

function makeQueue(
  options: { online?: () => boolean; initial?: QueuedOperation[]; now?: () => number } = {},
) {
  let counter = 0;
  let time = 1_000;
  const store = new MemoryQueueStore(options.initial ?? []);
  const queue = new OfflineQueue({
    store,
    now:
      options.now ??
      (() => {
        time += 1;
        return time;
      }),
    createId: () => `op-${++counter}`,
    isOnline: options.online ?? (() => true),
  });
  return { queue, store };
}

describe('offline queue', () => {
  it('persists an enqueued write with pending state', async () => {
    const { queue, store } = makeQueue();

    const operation = await queue.enqueue(CREATE);

    expect(operation.status).toBe('pending');
    expect(operation.idempotencyKey).toBe('key-1');
    expect(queue.getSnapshot()).toMatchObject({ pending: 1, total: 1 });
    expect(await store.read()).toHaveLength(1);
  });

  it('coalesces consecutive updates for one task and keeps the base version', async () => {
    const { queue } = makeQueue();

    await queue.enqueue(UPDATE);
    await queue.enqueue({
      ...UPDATE,
      label: 'Update priority on task #11',
      body: { priority: 'high', version: 5 },
    });

    const snapshot = queue.getSnapshot();
    expect(snapshot.total).toBe(1);
    expect(snapshot.operations[0]?.body).toEqual({ title: 'First', priority: 'high', version: 5 });
  });

  it('replays pending writes in creation order and marks them synced', async () => {
    const { queue } = makeQueue();
    await queue.enqueue(CREATE);
    await queue.enqueue(COMMENT);
    const sent: string[] = [];

    const summary = await queue.replay(async (operation) => {
      sent.push(operation.kind);
    });

    expect(sent).toEqual(['create-task', 'comment']);
    expect(summary).toMatchObject({ attempted: 2, succeeded: 2, conflicts: 0, failed: 0 });
    expect(queue.getSnapshot()).toMatchObject({ pending: 0, synced: 2 });
  });

  it('stops the run on a network failure and leaves the rest pending', async () => {
    const { queue } = makeQueue();
    await queue.enqueue(CREATE);
    await queue.enqueue(COMMENT);
    const failure = Object.assign(new Error('Failed to fetch'), { status: 0 });

    const summary = await queue.replay(async () => {
      throw failure;
    });

    expect(summary.stoppedOffline).toBe(true);
    const snapshot = queue.getSnapshot();
    expect(snapshot.pending).toBe(2);
    expect(snapshot.operations[0]?.attempts).toBe(1);
    expect(snapshot.operations[1]?.attempts).toBe(0);
  });

  it('does not replay anything while offline', async () => {
    const { queue } = makeQueue({ online: () => false });
    await queue.enqueue(CREATE);
    const transport = vi.fn(async () => {});

    const summary = await queue.replay(transport);

    expect(summary.stoppedOffline).toBe(true);
    expect(transport).not.toHaveBeenCalled();
    expect(queue.getSnapshot().pending).toBe(1);
  });

  it('marks version conflicts and keeps later operations running', async () => {
    const { queue } = makeQueue();
    await queue.enqueue(UPDATE);
    await queue.enqueue(COMMENT);

    const summary = await queue.replay(async (operation) => {
      if (operation.id === 'op-1') {
        throw Object.assign(new Error('This task changed on the server.'), {
          status: 409,
          code: 'version_conflict',
          body: { current_version: 9 },
        });
      }
    });

    expect(summary.conflicts).toBe(1);
    const snapshot = queue.getSnapshot();
    expect(snapshot.conflicts).toBe(1);
    expect(snapshot.synced).toBe(1);
    expect(snapshot.operations[0]?.conflict).toEqual({
      message: 'This task changed on the server.',
      currentVersion: 9,
    });
  });

  it('marks non-conflict HTTP errors failed until retried by hand', async () => {
    const { queue } = makeQueue();
    await queue.enqueue(UPDATE);
    const failing = vi.fn(async () => {
      throw Object.assign(new Error('Invalid value'), { status: 422, code: 'validation_error' });
    });

    await queue.replay(failing);
    expect(queue.getSnapshot().failed).toBe(1);
    expect(queue.getSnapshot().operations[0]?.status).toBe('failed');

    await queue.replay(failing);
    expect(failing).toHaveBeenCalledTimes(1); // failed ops are not auto-retried
    expect(await queue.retry('op-1')).toBe(true);
    expect(queue.getSnapshot().operations[0]?.status).toBe('pending');
  });

  it('cancels a queued operation but refuses one in flight', async () => {
    const { queue } = makeQueue();
    await queue.enqueue(CREATE);
    expect(await queue.cancel('op-1')).toBe(true);
    expect(queue.getSnapshot().total).toBe(0);

    await queue.enqueue(COMMENT);
    let release: (() => void) | undefined;
    const replaying = queue.replay(
      () =>
        new Promise<void>((resolve) => {
          release = resolve;
        }),
    );
    await vi.waitFor(() => {
      expect(queue.getSnapshot().operations[0]?.status).toBe('syncing');
    });
    expect(await queue.cancel('op-2')).toBe(false);
    release?.();
    await replaying;
  });

  it('resolves a conflict by rebasing the body on the latest version', async () => {
    const { queue } = makeQueue();
    await queue.enqueue(UPDATE);
    await queue.replay(async () => {
      throw Object.assign(new Error('conflict'), { status: 409, code: 'version_conflict' });
    });

    expect(await queue.resolveConflict('op-1', { version: 12 })).toBe(true);
    const rebased = queue.getSnapshot().operations[0];
    expect(rebased?.status).toBe('pending');
    expect(rebased?.body).toEqual({ title: 'First', version: 12 });
    expect(rebased?.expectedVersion).toBe(12);

    await queue.replay(async () => {});
    expect(queue.getSnapshot().synced).toBe(1);
  });

  it('prunes synced operations older than a day on load', async () => {
    const now = Date.now();
    const { queue } = makeQueue({
      now: () => now,
      initial: [
        {
          ...CREATE,
          id: 'old',
          status: 'synced',
          createdAt: now - 2 * 24 * 60 * 60 * 1000,
          updatedAt: now - 2 * 24 * 60 * 60 * 1000,
          syncedAt: now - 2 * 24 * 60 * 60 * 1000,
          attempts: 1,
        },
      ],
    });

    await queue.init();

    expect(queue.getSnapshot().total).toBe(0);
  });

  it('keeps a retryable 409 pending with backoff instead of a dead conflict', async () => {
    const { queue } = makeQueue();
    await queue.enqueue({ ...CREATE, idempotencyKey: 'key-1' });

    await queue.replay(async () => {
      throw Object.assign(new Error('A request with this key is in progress.'), {
        status: 409,
        code: 'idempotency_in_progress',
      });
    });

    const operation = queue.getSnapshot().operations[0];
    expect(operation?.status).toBe('pending');
    expect(operation?.conflict).toBeUndefined();
    expect(operation?.nextAttemptAt).toBeGreaterThan(0);
    expect(queue.getSnapshot().conflicts).toBe(0);
  });

  it('backs off on server errors and retries them later', async () => {
    let failing = true;
    const { queue } = makeQueue();
    await queue.enqueue(CREATE);
    const transport = async () => {
      if (failing) throw Object.assign(new Error('boom'), { status: 503 });
    };

    await queue.replay(transport);
    expect(queue.getSnapshot().operations[0]?.status).toBe('pending');
    expect(queue.getSnapshot().operations[0]?.nextAttemptAt).toBeGreaterThan(0);
    // Not due yet: a second replay does not call the transport again.
    await queue.replay(transport);

    failing = false;
    await queue.retry('op-1');
    await queue.replay(transport);
    expect(queue.getSnapshot().synced).toBe(1);
  });

  it('keeps in-memory operations when the store read fails, and persists nothing', async () => {
    let failRead = true;
    const written: unknown[] = [];
    const store = {
      read: async () => {
        if (failRead) throw new Error('IndexedDB read failed');
        return [];
      },
      write: async (operations: readonly unknown[]) => {
        written.push(operations);
      },
    };
    const queue = new OfflineQueue({ store, now: () => 1, createId: () => 'op-1' });

    await expect(queue.init()).rejects.toThrow('IndexedDB read failed');
    expect(queue.getSnapshot().storageError).toBe('IndexedDB read failed');
    await expect(queue.enqueue(CREATE)).rejects.toThrow('IndexedDB read failed');
    expect(written).toEqual([]);

    failRead = false;
    await queue.init();
    expect(queue.getSnapshot().storageError).toBeNull();
    await queue.enqueue(CREATE);
    expect(written).toHaveLength(1);
  });

  it('reloads operations persisted by another tab', async () => {
    const store = new MemoryQueueStore();
    const first = new OfflineQueue({ store, now: () => 10, createId: () => 'a' });
    const second = new OfflineQueue({ store, now: () => 20, createId: () => 'b' });
    await first.enqueue(CREATE);

    await second.reload();

    expect(second.getSnapshot().pending).toBe(1);
  });

  it('publishes snapshots to subscribers', async () => {
    const { queue } = makeQueue();
    const listener = vi.fn();
    queue.subscribe(listener);

    await queue.enqueue(CREATE);

    expect(listener).toHaveBeenLastCalledWith(expect.objectContaining({ pending: 1 }));
  });

  it('refuses to grow past the active-operation cap', async () => {
    const { queue } = makeQueue();
    for (let index = 0; index < 100; index += 1) {
      await queue.enqueue({ ...CREATE, label: `Create ${index}` });
    }

    await expect(queue.enqueue(CREATE)).rejects.toThrow(/queue is full/i);
  });
});

describe('queue error classification', () => {
  it('recognises network failures', () => {
    expect(isNetworkError(Object.assign(new Error('x'), { status: 0 }))).toBe(true);
    expect(isNetworkError(Object.assign(new Error('x'), { code: 'network_error' }))).toBe(true);
    expect(isNetworkError(new TypeError('Failed to fetch'))).toBe(true);
    expect(isNetworkError(Object.assign(new Error('x'), { status: 422 }))).toBe(false);
  });

  it('recognises version conflicts, not every 409', () => {
    expect(isVersionConflict(Object.assign(new Error('x'), { code: 'version_conflict' }))).toBe(
      true,
    );
    expect(
      isVersionConflict(
        Object.assign(new Error('x'), { status: 409, body: { current_version: 4 } }),
      ),
    ).toBe(true);
    // A bare 409 (e.g. idempotency_in_progress) is retryable, not a conflict.
    expect(isVersionConflict(Object.assign(new Error('x'), { status: 409 }))).toBe(false);
    expect(isVersionConflict(Object.assign(new Error('x'), { status: 500 }))).toBe(false);
  });

  it('classifies retryable failures separately from permanent ones', () => {
    expect(isRetryableError(Object.assign(new Error('x'), { status: 429 }))).toBe(true);
    expect(isRetryableError(Object.assign(new Error('x'), { status: 409 }))).toBe(true);
    expect(isRetryableError(Object.assign(new Error('x'), { status: 503 }))).toBe(true);
    expect(isRetryableError(Object.assign(new Error('x'), { status: 422 }))).toBe(false);
    expect(isRetryableError(new TypeError('Failed to fetch'))).toBe(true);
  });

  it('reads the current version from a conflict body when present', () => {
    expect(currentVersionFromError({ body: { current_version: 4 } })).toBe(4);
    expect(currentVersionFromError({ body: { version: 6 } })).toBe(6);
    expect(currentVersionFromError({ body: { detail: { current_version: 8 } } })).toBe(8);
    expect(currentVersionFromError(new Error('x'))).toBeUndefined();
  });

  it('labels every status', () => {
    expect(queuedLabelForStatus('conflict')).toBe('Conflict');
    expect(queuedLabelForStatus('synced')).toBe('Synced');
  });
});

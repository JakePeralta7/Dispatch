import { beforeEach, describe, expect, it } from 'vitest';
import { offlineQueueForUser } from './queueClient';
import { queueStorageKey } from './storage';

const CREATE = {
  kind: 'create-task' as const,
  label: 'Create task "Fix login"',
  projectId: 7,
  taskId: null,
  method: 'POST' as const,
  path: '/projects/7/tasks',
  body: { title: 'Fix login' },
  idempotencyKey: 'key-1',
};

describe('per-user queues', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('keeps one account from reading or replaying another account’s writes', async () => {
    const alice = offlineQueueForUser(101);
    const bob = offlineQueueForUser(102);

    await alice.enqueue(CREATE);
    await bob.reload();

    expect(alice.getSnapshot().pending).toBe(1);
    expect(bob.getSnapshot().total).toBe(0);
    expect(window.localStorage.getItem(queueStorageKey(101))).toContain('create-task');
    expect(window.localStorage.getItem(queueStorageKey(102))).toBeNull();
  });
});

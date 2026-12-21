import { beforeEach, describe, expect, it } from 'vitest';
import {
  createQueueStore,
  IndexedDbQueueStore,
  LocalStorageQueueStore,
  MemoryQueueStore,
  parseStoredOperations,
  QUEUE_STORAGE_KEY,
} from './storage';
import type { QueuedOperation } from './types';

function operation(overrides: Partial<QueuedOperation> = {}): QueuedOperation {
  return {
    id: 'op-1',
    kind: 'create-task',
    status: 'pending',
    label: 'Create task "Fix login"',
    projectId: 7,
    taskId: null,
    method: 'POST',
    path: '/projects/7/tasks',
    body: { title: 'Fix login' },
    idempotencyKey: 'key-1',
    createdAt: 1,
    updatedAt: 1,
    attempts: 0,
    ...overrides,
  };
}

describe('queue storage', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('round-trips through the memory store', async () => {
    const store = new MemoryQueueStore();
    await store.write([operation()]);
    expect(await store.read()).toEqual([operation()]);
  });

  it('round-trips through localStorage', async () => {
    const store = new LocalStorageQueueStore(window.localStorage);
    await store.write([operation(), operation({ id: 'op-2', status: 'failed' })]);

    const read = await store.read();

    expect(read.map((entry) => entry.id)).toEqual(['op-1', 'op-2']);
    expect(window.localStorage.getItem(QUEUE_STORAGE_KEY)).toContain('op-1');
  });

  it('survives corrupt localStorage content', async () => {
    window.localStorage.setItem(QUEUE_STORAGE_KEY, '{not json');
    expect(await new LocalStorageQueueStore(window.localStorage).read()).toEqual([]);
  });

  it('drops malformed rows and turns a dead syncing row back into pending', () => {
    const parsed = parseStoredOperations([
      operation({ status: 'syncing' }),
      { id: 'broken' },
      null,
      operation({ id: 'op-2', status: 'conflict' }),
    ]);

    expect(parsed.map((entry) => [entry.id, entry.status])).toEqual([
      ['op-1', 'pending'],
      ['op-2', 'conflict'],
    ]);
  });

  it('falls back to localStorage when IndexedDB is unavailable (jsdom)', () => {
    expect(createQueueStore()).toBeInstanceOf(LocalStorageQueueStore);
  });

  it('exposes an IndexedDB-backed store class', () => {
    expect(new IndexedDbQueueStore()).toBeInstanceOf(IndexedDbQueueStore);
  });
});

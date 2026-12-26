import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { installFetchStub, setCsrfCookie } from '../../test/fetchStub';
import {
  OfflineQueueProvider,
  offlineQueueForUser,
  sendQueuedOperation,
  useOfflineQueueInstance,
  useOfflineQueueReadOnly,
} from './queueClient';
import { queueStorageKey } from './storage';

function Probe() {
  const queue = useOfflineQueueInstance();
  const readOnly = useOfflineQueueReadOnly();
  return (
    <div>
      <span data-testid="read-only">{String(readOnly)}</span>
      <button type="button" onClick={() => void queue.enqueue(CREATE)}>
        enqueue
      </button>
    </div>
  );
}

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
    const replayed: string[] = [];
    await bob.replay(async (operation) => {
      replayed.push(operation.id);
    });

    expect(alice.getSnapshot().pending).toBe(1);
    expect(bob.getSnapshot().total).toBe(0);
    expect(replayed).toEqual([]);
    expect(window.localStorage.getItem(queueStorageKey(101))).toContain('create-task');
    expect(JSON.parse(window.localStorage.getItem(queueStorageKey(102)) ?? '[]')).toEqual([]);
  });

  describe('replay transport', () => {
    afterEach(() => {
      vi.unstubAllGlobals();
      setCsrfCookie(null);
    });

    it('primes CSRF and replays through the API client', async () => {
      setCsrfCookie(null);
      const calls: string[] = [];
      let replayedHeaders: Headers | undefined;
      installFetchStub({
        '/auth/csrf': () => {
          calls.push('csrf');
          setCsrfCookie('replayed-csrf');
          return { body: { csrf_token: 'replayed-csrf' } };
        },
        '/projects/7/tasks': (init) => {
          calls.push(init.method ?? 'GET');
          replayedHeaders = new Headers(init.headers);
          return { body: { id: 1 } };
        },
      });

      await sendQueuedOperation({
        ...CREATE,
        id: 'op-1',
        status: 'pending',
        createdAt: 0,
        updatedAt: 0,
        attempts: 0,
      });

      expect(calls).toEqual(['csrf', 'POST']);
      expect(replayedHeaders?.get('X-CSRF-Token')).toBe('replayed-csrf');
      expect(replayedHeaders?.get('Idempotency-Key')).toBe('key-1');
    });
  });

  it('namespaces by the provided user (never anonymous) and exposes read-only mode', async () => {
    render(
      <OfflineQueueProvider userId={55} readOnly>
        <Probe />
      </OfflineQueueProvider>,
    );

    expect(screen.getByTestId('read-only')).toHaveTextContent('true');
    fireEvent.click(screen.getByRole('button', { name: 'enqueue' }));
    await waitFor(() => {
      expect(window.localStorage.getItem(queueStorageKey(55))).toContain('create-task');
    });
    expect(window.localStorage.getItem(queueStorageKey(null))).toBeNull();
  });
});

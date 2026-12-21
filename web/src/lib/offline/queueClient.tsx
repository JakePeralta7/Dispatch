/**
 * Browser wiring for the offline queue: one queue per user, the replay
 * transport over the app's API client, React hooks, and the connectivity
 * listeners that retry when the network returns.
 *
 * Queues are namespaced by user id (storage and in-memory instances): the
 * signed-in account can only see and replay its own queued writes. Replay
 * and every queue mutation run under one Web Lock, so two tabs can never
 * read-modify-write the same stored array into a duplicate or lost
 * operation.
 */
import { useQueryClient } from '@tanstack/react-query';
import { createContext, type ReactNode, useContext, useEffect, useMemo, useState } from 'react';
import { apiRequest, CSRF_COOKIE } from '../../api/client';
import { clearApiCacheStatus } from './cacheStatus';
import { OfflineQueue, type QueueSnapshot, type QueueTransport, type ReplaySummary } from './queue';
import { purgeOfflineCaches, readCacheOwner, writeCacheOwner } from './session';
import { createQueueStore, QUEUE_STORAGE_PREFIX } from './storage';
import type { QueuedOperation, QueueOperationInput } from './types';

const REPLAY_RETRY_INTERVAL_MS = 30_000;
const BACKGROUND_SYNC_TAG = 'dispatch-offline-queue';
const QUEUE_LOCK = 'dispatch-offline-queue';

const queues = new Map<string, OfflineQueue>();
let fallbackQueue: OfflineQueue | null = null;

function namespaceKey(userId: number | null): string {
  return userId === null ? 'anonymous' : String(userId);
}

/** The queue for one user (or the anonymous pre-login namespace). */
export function offlineQueueForUser(userId: number | null): OfflineQueue {
  const key = namespaceKey(userId);
  let queue = queues.get(key);
  if (queue === undefined) {
    queue = new OfflineQueue({ store: createQueueStore(userId) });
    queues.set(key, queue);
  }
  return queue;
}

/** Queue used outside a provider (tests, non-authenticated code paths). */
export function getOfflineQueue(): OfflineQueue {
  return fallbackQueue ?? offlineQueueForUser(null);
}

interface OfflineQueueContextValue {
  queue: OfflineQueue;
  readOnly: boolean;
}

const OfflineQueueContext = createContext<OfflineQueueContextValue | null>(null);

/**
 * Provides the signed-in user's queue; mounted by AppShell with the id from
 * `/auth/me`. A second account on the same browser gets its own namespace,
 * so it can never read or replay the first account's writes.
 */
export function OfflineQueueProvider({
  userId,
  readOnly = false,
  children,
}: {
  userId: number | null;
  /** Cold offline reopen: no queued writes until the session is verified. */
  readOnly?: boolean;
  children: ReactNode;
}) {
  const queue = useMemo(() => offlineQueueForUser(userId), [userId]);
  const value = useMemo(() => ({ queue, readOnly }), [queue, readOnly]);

  // A different account than the one that filled the HTTP cache: drop the
  // cached private JSON and the offline identity before anything renders.
  useEffect(() => {
    if (userId === null) return;
    const owner = readCacheOwner();
    if (owner !== null && owner !== userId) {
      void purgeOfflineCaches();
    }
    writeCacheOwner(userId);
  }, [userId]);

  return <OfflineQueueContext.Provider value={value}>{children}</OfflineQueueContext.Provider>;
}

/** The queue of the surrounding provider, or the default one in tests. */
export function useOfflineQueueInstance(): OfflineQueue {
  return useContext(OfflineQueueContext)?.queue ?? getOfflineQueue();
}

/**
 * Whether writes must be refused (cold offline reopen, identity not yet
 * verified by /auth/me). Reads and the queue panel stay available.
 */
export function useOfflineQueueReadOnly(): boolean {
  return useContext(OfflineQueueContext)?.readOnly ?? false;
}

/**
 * A replayed write is a mutation, so it needs the double-submit CSRF cookie
 * just like a live one. Usually it is already present (any earlier mutation
 * or the WebSocket ticket mint set it); otherwise mint it once, forgivingly -
 * the API client still retries once on a csrf_invalid 403.
 */
async function ensureCsrfCookie(): Promise<void> {
  if (typeof document === 'undefined' || document.cookie.includes(`${CSRF_COOKIE}=`)) return;
  try {
    await apiRequest('/auth/csrf');
  } catch {
    // The write's own CSRF retry is the recovery path.
  }
}

/** Replay transport: the same API client (CSRF, error envelope) as live writes. */
export const sendQueuedOperation: QueueTransport = async (operation: QueuedOperation) => {
  await ensureCsrfCookie();
  await apiRequest(operation.path, {
    method: operation.method,
    ...(operation.body === undefined ? {} : { body: JSON.stringify(operation.body) }),
    ...(operation.idempotencyKey === undefined
      ? {}
      : { headers: { 'Idempotency-Key': operation.idempotencyKey } }),
  });
};

/**
 * Serialise queue access across tabs with the Web Locks API when available.
 * Without it (older browsers, jsdom) callers still work, just unserialised.
 */
async function withQueueLock<T>(run: () => Promise<T>): Promise<T> {
  const locks = typeof navigator === 'undefined' ? undefined : navigator.locks;
  if (!locks) return run();
  return (await locks.request(QUEUE_LOCK, run)) as T;
}

/**
 * Every mutation re-reads the persisted queue inside the lock first: another
 * tab may have replayed or cancelled operations since this tab's last load,
 * and writing the stale in-memory array back would resurrect them.
 */
export async function enqueueOfflineOperation(
  queue: OfflineQueue,
  input: QueueOperationInput,
): Promise<QueuedOperation> {
  return withQueueLock(async () => {
    await queue.reload();
    return queue.enqueue(input);
  });
}

export async function cancelOfflineOperation(queue: OfflineQueue, id: string): Promise<boolean> {
  return withQueueLock(async () => {
    await queue.reload();
    return queue.cancel(id);
  });
}

export async function retryOfflineOperation(queue: OfflineQueue, id: string): Promise<boolean> {
  return withQueueLock(async () => {
    await queue.reload();
    return queue.retry(id);
  });
}

export async function resolveOfflineConflict(
  queue: OfflineQueue,
  id: string,
  version: number,
): Promise<boolean> {
  return withQueueLock(async () => {
    await queue.reload();
    return queue.resolveConflict(id, { version });
  });
}

interface SyncCapableRegistration extends ServiceWorkerRegistration {
  sync?: { register(tag: string): Promise<void> };
}

/**
 * Ask the service worker to wake us when connectivity returns (Background
 * Sync, Chromium only). Best effort: replay also runs immediately and on the
 * window `online` event, and the SW falls back to messaging open clients.
 */
async function registerBackgroundSync(): Promise<void> {
  if (typeof navigator === 'undefined' || !('serviceWorker' in navigator)) return;
  try {
    const registration = (await navigator.serviceWorker.getRegistration()) as
      | SyncCapableRegistration
      | undefined;
    await registration?.sync?.register(BACKGROUND_SYNC_TAG);
  } catch {
    // Unsupported or denied: the online listener covers it.
  }
}

/**
 * Replay queued writes now (online only), then arm background sync.
 * Resolves with the replay summary, or null when nothing was attempted.
 */
export async function requestQueueSync(
  queue: OfflineQueue = getOfflineQueue(),
): Promise<ReplaySummary | null> {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return null;
  return withQueueLock(async () => {
    await queue.reload();
    if (!queue.hasReplayable()) return null;
    const summary = await queue.replay(sendQueuedOperation);
    if (queue.hasReplayable()) await registerBackgroundSync();
    return summary;
  });
}

/** Live queue snapshot for the banner and the queue panel. */
export function useOfflineQueue(): QueueSnapshot {
  const current = useOfflineQueueInstance();
  const [snapshot, setSnapshot] = useState<QueueSnapshot>(() => current.getSnapshot());

  useEffect(() => {
    setSnapshot(current.getSnapshot());
    const unsubscribe = current.subscribe(setSnapshot);
    void current.init().catch(() => {
      // Reflected in snapshot.storageError; callers must not treat it as empty.
    });
    const onStorage = (event: StorageEvent) => {
      if (event.key === null || event.key.startsWith(QUEUE_STORAGE_PREFIX)) {
        void current.reload().catch(() => {});
      }
    };
    window.addEventListener('storage', onStorage);
    return () => {
      unsubscribe();
      window.removeEventListener('storage', onStorage);
    };
  }, [current]);

  return snapshot;
}

/** `navigator.onLine` as reactive state (browsers fire online/offline events). */
export function useOnlineStatus(): boolean {
  const [online, setOnline] = useState(
    () => typeof navigator === 'undefined' || navigator.onLine !== false,
  );

  useEffect(() => {
    const handleOnline = () => setOnline(true);
    const handleOffline = () => setOnline(false);
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, []);

  return online;
}

/**
 * Mount once (inside the queue provider): replay on mount, on `online`, on a
 * periodic tick while anything is pending, and when the service worker asks
 * (Background Sync event or a follow-up message).
 */
export function useOfflineSync(): void {
  const queryClient = useQueryClient();
  const queue = useOfflineQueueInstance();

  useEffect(() => {
    void queue.init().catch(() => {});
    const attempt = () => {
      void requestQueueSync(queue)
        .then((summary) => {
          // Synced writes happened outside the live mutation hooks, so their
          // targeted invalidations never ran: refresh every query once so the
          // board, lists, detail and inbox show the server's version.
          if (summary !== null && summary.succeeded > 0) void queryClient.invalidateQueries();
        })
        .catch(() => {
          // Storage failures are surfaced by the banner via the snapshot.
        });
    };
    attempt();
    const onOnline = () => {
      clearApiCacheStatus();
      attempt();
    };
    window.addEventListener('online', onOnline);
    const timer = window.setInterval(attempt, REPLAY_RETRY_INTERVAL_MS);
    const container = 'serviceWorker' in navigator ? navigator.serviceWorker : null;
    const onMessage = (event: MessageEvent) => {
      const data = event.data as { type?: unknown } | null;
      if (data !== null && typeof data === 'object' && data.type === 'dispatch:replay-queue') {
        attempt();
      }
    };
    container?.addEventListener('message', onMessage);
    // Best effort: keep queued writes from being evicted under pressure.
    void navigator.storage?.persist?.().catch(() => {});
    return () => {
      window.removeEventListener('online', onOnline);
      window.clearInterval(timer);
      container?.removeEventListener('message', onMessage);
    };
  }, [queryClient, queue]);
}

/** Test-only: swap the default queue so component tests start clean. */
export function __setOfflineQueueForTests(next: OfflineQueue | null): void {
  fallbackQueue = next;
}

/**
 * Browser wiring for the offline queue: the one queue instance, the replay
 * transport over the app's API client, React hooks and the connectivity
 * listeners that retry when the network returns.
 *
 * The queue is a module singleton so every mutation hook, the banner and the
 * queue panel see the same operations. Storage is chosen per environment
 * (IndexedDB, localStorage, memory) in `storage.ts`.
 */
import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { apiRequest, CSRF_COOKIE } from '../../api/client';
import { OfflineQueue, type QueueSnapshot, type QueueTransport, type ReplaySummary } from './queue';
import { createQueueStore } from './storage';
import type { QueuedOperation } from './types';

const REPLAY_RETRY_INTERVAL_MS = 30_000;
const BACKGROUND_SYNC_TAG = 'dispatch-offline-queue';
const REPLAY_LOCK = 'dispatch-offline-queue';

let queue: OfflineQueue | null = null;

export function getOfflineQueue(): OfflineQueue {
  queue ??= new OfflineQueue({ store: createQueueStore() });
  return queue;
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
 * Serialise replay across tabs with the Web Locks API when available. A
 * second tab waits, then re-reads the queue (reload) and finds it empty
 * instead of replaying the same operations twice.
 */
async function withReplayLock<T>(run: () => Promise<T>): Promise<T> {
  const locks = typeof navigator === 'undefined' ? undefined : navigator.locks;
  if (!locks) return run();
  return (await locks.request(REPLAY_LOCK, run)) as T;
}

/**
 * Replay queued writes now (online only), then arm background sync.
 * Resolves with the replay summary, or null when nothing was attempted.
 */
export async function requestQueueSync(): Promise<ReplaySummary | null> {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return null;
  const current = getOfflineQueue();
  return withReplayLock(async () => {
    await current.reload();
    if (!current.hasReplayable()) return null;
    const summary = await current.replay(sendQueuedOperation);
    if (current.hasReplayable()) await registerBackgroundSync();
    return summary;
  });
}

/** Live queue snapshot for the banner and the queue panel. */
export function useOfflineQueue(): QueueSnapshot {
  const current = getOfflineQueue();
  const [snapshot, setSnapshot] = useState<QueueSnapshot>(() => current.getSnapshot());

  useEffect(() => {
    const unsubscribe = current.subscribe(setSnapshot);
    void current.init().then(() => setSnapshot(current.getSnapshot()));
    return unsubscribe;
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
 * Mount once (AppShell): replay on mount, on `online`, on a periodic tick
 * while anything is pending, and when the service worker asks (Background
 * Sync event or a follow-up message).
 */
export function useOfflineSync(): void {
  const queryClient = useQueryClient();
  useEffect(() => {
    const current = getOfflineQueue();
    void current.init();
    const attempt = () => {
      void requestQueueSync().then((summary) => {
        // Synced writes happened outside the live mutation hooks, so their
        // targeted invalidations never ran: refresh every query once so the
        // board, lists, detail and inbox show the server's version.
        if (summary !== null && summary.succeeded > 0) void queryClient.invalidateQueries();
      });
    };
    attempt();
    window.addEventListener('online', attempt);
    const timer = window.setInterval(attempt, REPLAY_RETRY_INTERVAL_MS);
    const container = 'serviceWorker' in navigator ? navigator.serviceWorker : null;
    const onMessage = (event: MessageEvent) => {
      const data = event.data as { type?: unknown } | null;
      if (data !== null && typeof data === 'object' && data.type === 'dispatch:replay-queue') {
        attempt();
      }
    };
    container?.addEventListener('message', onMessage);
    return () => {
      window.removeEventListener('online', attempt);
      window.clearInterval(timer);
      container?.removeEventListener('message', onMessage);
    };
  }, [queryClient]);
}

/** Test-only: swap the singleton so component tests start from a clean queue. */
export function __setOfflineQueueForTests(next: OfflineQueue | null): void {
  queue = next;
}

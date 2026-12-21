/**
 * Connectivity / offline-queue banner, mounted in the app shell.
 *
 * Hidden while online with an empty queue. Offline it states what is being
 * shown (saved data and its age, when the service worker served a cached
 * API response) and how many writes are waiting; online with a backlog it
 * reports syncing or the operations that need attention. The queue panel is
 * the only place writes are acted on.
 */
import { Alert, Button } from '@ui';
import { lazy, Suspense, useState } from 'react';
import { useApiCacheFreshness } from '../../lib/offline/cacheStatus';
import {
  useOfflineQueue,
  useOfflineQueueReadOnly,
  useOfflineSync,
  useOnlineStatus,
} from '../../lib/offline/queueClient';

// The panel is opened on demand; keeping it out of the entry chunk matches
// the router's lazy-page pattern.
const SyncQueuePanel = lazy(() =>
  import('./SyncQueuePanel').then((module) => ({ default: module.SyncQueuePanel })),
);

export function OfflineStatus() {
  // Mounted once in the shell: owns replay-on-reconnect for this user's queue.
  useOfflineSync();
  const online = useOnlineStatus();
  const readOnly = useOfflineQueueReadOnly();
  const queue = useOfflineQueue();
  const freshness = useApiCacheFreshness();
  const [panelOpen, setPanelOpen] = useState(false);

  const unsynced = queue.pending + queue.conflicts + queue.failed;
  const needsAttention = queue.conflicts + queue.failed;
  if (online && unsynced === 0 && queue.storageError === null) return null;

  const parts: string[] = [];
  if (!online) {
    parts.push(
      freshness.label === null
        ? "You're offline. Recently viewed pages may still be available."
        : `You're offline. Showing saved data from ${freshness.label}.`,
    );
  }
  if (queue.pending > 0) {
    parts.push(`${queue.pending} ${queue.pending === 1 ? 'change' : 'changes'} waiting to sync.`);
  }
  if (needsAttention > 0) {
    parts.push(
      `${needsAttention} ${needsAttention === 1 ? 'change needs' : 'changes need'} attention.`,
    );
  }
  if (!online && readOnly) {
    parts.push('Changes are disabled until you reconnect.');
  }
  if (queue.storageError !== null) {
    parts.push(`Offline changes are unavailable: ${queue.storageError}`);
  }
  if (online && queue.pending > 0 && needsAttention === 0) {
    parts.push(queue.isReplaying ? 'Syncing now.' : 'Waiting to sync.');
  }

  return (
    <>
      <div className="px-4 pt-3 lg:px-8">
        <Alert
          variant={needsAttention > 0 || queue.storageError !== null ? 'warning' : 'info'}
          role="status"
          className="flex flex-wrap items-center gap-3"
        >
          <span className="min-w-0 flex-1">{parts.join(' ')}</span>
          {unsynced > 0 ? (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              className="touch-target"
              onClick={() => setPanelOpen(true)}
            >
              View offline changes
            </Button>
          ) : null}
        </Alert>
      </div>
      {panelOpen ? (
        <Suspense fallback={null}>
          <SyncQueuePanel onClose={() => setPanelOpen(false)} />
        </Suspense>
      ) : null}
    </>
  );
}

import { useOfflineSync } from '../../lib/offline/queueClient';

/**
 * Eager sync owner mounted in the app shell: owns replay-on-reconnect,
 * periodic retry, and service-worker sync messages for this user's queue.
 * Kept separate from the lazy visual OfflineStatus banner so sync is not
 * delayed by the banner chunk.
 */
export function OfflineSyncOwner() {
  useOfflineSync();
  return null;
}

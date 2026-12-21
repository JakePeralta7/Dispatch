/**
 * Auth-change cleanup for everything the web app cached about a user.
 *
 * The service worker's API cache and the TanStack cache hold private JSON;
 * the offline profile holds a display identity. None of it may survive a
 * logout or a different login on the same browser profile. Static/shell
 * caches are untouched: they contain no user data and keep the app booting
 * offline.
 */
import { clearApiCacheStatus } from './cacheStatus';
import { clearOfflineProfile } from './offlineProfile';

export const CACHE_OWNER_KEY = 'dispatch:cache-owner:v1';
const API_CACHE_PREFIX = 'dispatch-api-';

/** Last user the HTTP cache was populated for (non-secret id only). */
export function readCacheOwner(): number | null {
  try {
    const raw = window.localStorage.getItem(CACHE_OWNER_KEY);
    if (raw === null) return null;
    const id = Number(raw);
    return Number.isInteger(id) && id > 0 ? id : null;
  } catch {
    return null;
  }
}

export function writeCacheOwner(userId: number): void {
  try {
    window.localStorage.setItem(CACHE_OWNER_KEY, String(userId));
  } catch {
    // Best effort; the logout/login purge still runs.
  }
}

/**
 * Drop every trace of the previous session: cached API responses (in the
 * page and, via a message, the service worker), the freshness map and the
 * offline identity. The write queue is per-user namespaced and is left for
 * its owner to replay after signing back in.
 */
export async function purgeOfflineCaches(): Promise<void> {
  clearApiCacheStatus();
  clearOfflineProfile();
  try {
    if (typeof caches !== 'undefined') {
      const names = await caches.keys();
      await Promise.all(
        names
          .filter((name) => name.startsWith(API_CACHE_PREFIX))
          .map((name) => caches.delete(name)),
      );
    }
  } catch {
    // Fall through to the worker message below.
  }
  try {
    const registration =
      typeof navigator !== 'undefined' && 'serviceWorker' in navigator
        ? await navigator.serviceWorker.getRegistration()
        : undefined;
    registration?.active?.postMessage({ type: 'dispatch:clear-api-cache' });
  } catch {
    // Best effort; the page-side deletion above is the primary path.
  }
}

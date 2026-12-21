/**
 * Freshness of API responses the service worker served from its cache.
 *
 * The service worker stamps every cached API response with
 * `X-Dispatch-Cached-At` and, when it serves one while offline, posts a
 * `dispatch:api-cache-served` message to the page. This module keeps the
 * oldest stamp seen this session so the offline banner can say how old the
 * data on screen may be. It holds no response bodies, only a URL -> time map.
 */
import { useEffect, useState } from 'react';

export interface ApiCacheServedMessage {
  type: 'dispatch:api-cache-served';
  url: string;
  cachedAt: number;
}

const servedAt = new Map<string, number>();
const listeners = new Set<() => void>();

export function isApiCacheServedMessage(value: unknown): value is ApiCacheServedMessage {
  if (value === null || typeof value !== 'object') return false;
  const record = value as Record<string, unknown>;
  return (
    record.type === 'dispatch:api-cache-served' &&
    typeof record.url === 'string' &&
    typeof record.cachedAt === 'number' &&
    Number.isFinite(record.cachedAt) &&
    record.cachedAt > 0
  );
}

/** Record one cached response; keeps the earliest time per URL. */
export function noteApiCacheServed(message: ApiCacheServedMessage): void {
  const existing = servedAt.get(message.url);
  if (existing !== undefined && existing <= message.cachedAt) return;
  servedAt.set(message.url, message.cachedAt);
  for (const listener of listeners) listener();
}

export function clearApiCacheStatus(): void {
  servedAt.clear();
  for (const listener of listeners) listener();
}

/** Oldest cached response time in this session, or null when nothing hit. */
export function oldestApiCacheAt(): number | null {
  let oldest: number | null = null;
  for (const at of servedAt.values()) {
    if (oldest === null || at < oldest) oldest = at;
  }
  return oldest;
}

/** Human age of a cache stamp ("just now", "5 minutes ago", ...). */
export function formatCacheAge(cachedAt: number, now = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - cachedAt) / 1000));
  if (seconds < 60) return 'just now';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return minutes === 1 ? '1 minute ago' : `${minutes} minutes ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return hours === 1 ? '1 hour ago' : `${hours} hours ago`;
  const days = Math.round(hours / 24);
  return days === 1 ? '1 day ago' : `${days} days ago`;
}

/**
 * Oldest served-from-cache stamp, kept live from service-worker messages.
 * Also ticks once a minute so the rendered age does not go stale.
 */
export function useApiCacheFreshness(): { cachedAt: number | null; label: string | null } {
  const [cachedAt, setCachedAt] = useState<number | null>(oldestApiCacheAt);

  useEffect(() => {
    const update = () => setCachedAt(oldestApiCacheAt());
    listeners.add(update);
    const container = 'serviceWorker' in navigator ? navigator.serviceWorker : null;
    const onMessage = (event: MessageEvent) => {
      if (isApiCacheServedMessage(event.data)) noteApiCacheServed(event.data);
    };
    container?.addEventListener('message', onMessage);
    const timer = window.setInterval(update, 60_000);
    return () => {
      listeners.delete(update);
      container?.removeEventListener('message', onMessage);
      window.clearInterval(timer);
    };
  }, []);

  return { cachedAt, label: cachedAt === null ? null : formatCacheAge(cachedAt) };
}

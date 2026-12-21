import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import {
  clearApiCacheStatus,
  formatCacheAge,
  isApiCacheServedMessage,
  noteApiCacheServed,
  oldestApiCacheAt,
  useApiCacheFreshness,
} from './cacheStatus';

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;

describe('cache freshness', () => {
  beforeEach(() => {
    clearApiCacheStatus();
  });

  it('formats ages from seconds to days', () => {
    const now = 10 * HOUR;
    expect(formatCacheAge(now - 5_000, now)).toBe('just now');
    expect(formatCacheAge(now - MINUTE, now)).toBe('1 minute ago');
    expect(formatCacheAge(now - 5 * MINUTE, now)).toBe('5 minutes ago');
    expect(formatCacheAge(now - HOUR, now)).toBe('1 hour ago');
    expect(formatCacheAge(now - 3 * HOUR, now)).toBe('3 hours ago');
    expect(formatCacheAge(now - 26 * HOUR, now)).toBe('1 day ago');
    expect(formatCacheAge(now - 3 * 24 * HOUR, now)).toBe('3 days ago');
  });

  it('keeps the oldest stamp per URL and overall', () => {
    noteApiCacheServed({ type: 'dispatch:api-cache-served', url: '/a', cachedAt: 500 });
    noteApiCacheServed({ type: 'dispatch:api-cache-served', url: '/b', cachedAt: 300 });
    noteApiCacheServed({ type: 'dispatch:api-cache-served', url: '/a', cachedAt: 900 });
    expect(oldestApiCacheAt()).toBe(300);
  });

  it('validates the message shape', () => {
    expect(
      isApiCacheServedMessage({ type: 'dispatch:api-cache-served', url: '/a', cachedAt: 1 }),
    ).toBe(true);
    expect(isApiCacheServedMessage({ type: 'dispatch:api-cache-served', url: '/a' })).toBe(false);
    expect(isApiCacheServedMessage({ type: 'other', url: '/a', cachedAt: 1 })).toBe(false);
    expect(isApiCacheServedMessage(null)).toBe(false);
  });

  it('updates the hook when a cached response is recorded', () => {
    const { result } = renderHook(() => useApiCacheFreshness());
    expect(result.current.label).toBeNull();

    act(() => {
      noteApiCacheServed({
        type: 'dispatch:api-cache-served',
        url: '/api/v1/projects',
        cachedAt: Date.now() - 5 * MINUTE,
      });
    });

    expect(result.current.cachedAt).not.toBeNull();
    expect(result.current.label).toBe('5 minutes ago');
  });
});

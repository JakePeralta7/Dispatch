import {
  installVitePreloadErrorHandler,
  PRELOAD_RELOAD_GUARD_WINDOW_MS,
} from '@jakeperalta7/ui-components/lib/preloadError';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const STORAGE_KEY = 'dispatch:vite-preload-error-reload-at';

function memoryStorage(): Pick<Storage, 'getItem' | 'setItem'> {
  const values = new Map<string, string>();
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => {
      values.set(key, value);
    },
  };
}

describe('vite:preloadError handler', () => {
  const reload = vi.fn(() => undefined);
  let storage: Pick<Storage, 'getItem' | 'setItem'>;
  let now = 1_000_000;
  let uninstall: (() => void) | undefined;

  beforeEach(() => {
    reload.mockClear();
    now = 1_000_000;
    storage = memoryStorage();
    const options = { storageKey: STORAGE_KEY, storage, reload, now: () => now };
    uninstall = installVitePreloadErrorHandler(options);
    // Installing again for the same key is a no-op (registered once at entry).
    installVitePreloadErrorHandler(options);
  });

  afterEach(() => {
    uninstall?.();
  });

  function dispatchPreloadError(): void {
    window.dispatchEvent(new Event('vite:preloadError'));
  }

  it('reloads the page once on a preload error', () => {
    dispatchPreloadError();

    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('does not reload again inside the guard window', () => {
    dispatchPreloadError();
    dispatchPreloadError();
    dispatchPreloadError();

    expect(reload).toHaveBeenCalledTimes(1);
    expect(storage.getItem(STORAGE_KEY)).toBe(String(now));
  });

  it('reloads again once the guard window has expired', () => {
    dispatchPreloadError();
    now += PRELOAD_RELOAD_GUARD_WINDOW_MS + 1;
    dispatchPreloadError();

    expect(reload).toHaveBeenCalledTimes(2);
  });

  it('ignores non-preload errors', () => {
    window.dispatchEvent(new Event('error'));
    window.dispatchEvent(new Event('unhandledrejection'));

    expect(reload).not.toHaveBeenCalled();
  });
});

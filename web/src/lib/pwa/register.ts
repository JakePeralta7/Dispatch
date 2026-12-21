/**
 * Service-worker registration for the installable app.
 *
 * Registration is an enhancement, never a dependency: it is skipped in dev
 * (a cache-first worker would shadow Vite's HMR modules), when the browser
 * has no serviceWorker, and its promise rejection is swallowed. The worker
 * itself lives at `web/public/sw.js` and is served at the app base.
 */

export interface ServiceWorkerRegistrar {
  register(url: string, options?: { scope?: string }): Promise<unknown>;
}

export interface RegisterServiceWorkerOptions {
  /** Defaults to `import.meta.env.DEV`; tests pass `false` to exercise prod. */
  dev?: boolean;
  /** Defaults to `import.meta.env.BASE_URL`. */
  baseUrl?: string;
  /** Defaults to `navigator.serviceWorker` when supported. */
  container?: ServiceWorkerRegistrar | null;
  windowRef?: Pick<Window, 'addEventListener'> | null;
  documentRef?: Pick<Document, 'readyState'> | null;
}

/**
 * Register `/sw.js` once the page has loaded. Returns whether registration
 * was attempted (false in dev or without service-worker support).
 */
export function registerServiceWorker(options: RegisterServiceWorkerOptions = {}): boolean {
  const dev = options.dev ?? import.meta.env.DEV;
  if (dev) return false;
  const container =
    options.container ??
    (typeof navigator !== 'undefined' && 'serviceWorker' in navigator
      ? navigator.serviceWorker
      : null);
  if (container === null || container === undefined) return false;
  const base = options.baseUrl ?? import.meta.env.BASE_URL;
  const windowRef = options.windowRef ?? (typeof window === 'undefined' ? null : window);
  const documentRef = options.documentRef ?? (typeof document === 'undefined' ? null : document);

  const register = () => {
    void container.register(`${base}sw.js`, { scope: base }).catch(() => {
      // Offline-first is a progressive enhancement; the app works without.
    });
  };

  if (documentRef === null || documentRef.readyState === 'complete') {
    register();
  } else {
    windowRef?.addEventListener('load', register, { once: true });
  }
  return true;
}

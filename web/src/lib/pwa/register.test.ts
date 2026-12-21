import { describe, expect, it, vi } from 'vitest';
import { registerServiceWorker, type ServiceWorkerRegistrar } from './register';

function fakeContainer() {
  const register = vi.fn(async () => ({}) as ServiceWorkerRegistration);
  const container: ServiceWorkerRegistrar = { register };
  return { container, register };
}

describe('registerServiceWorker', () => {
  it('does nothing in dev', () => {
    const { container, register } = fakeContainer();
    const added = vi.fn();

    const attempted = registerServiceWorker({
      dev: true,
      container,
      baseUrl: '/',
      documentRef: { readyState: 'complete' } as Document,
      windowRef: { addEventListener: added } as unknown as Window,
    });

    expect(attempted).toBe(false);
    expect(register).not.toHaveBeenCalled();
    expect(added).not.toHaveBeenCalled();
  });

  it('does nothing without service-worker support', () => {
    expect(
      registerServiceWorker({
        dev: false,
        container: null,
        documentRef: { readyState: 'complete' } as Document,
      }),
    ).toBe(false);
  });

  it('registers the worker at the app base once the page is loaded', () => {
    const { container, register } = fakeContainer();

    const attempted = registerServiceWorker({
      dev: false,
      container,
      baseUrl: '/',
      documentRef: { readyState: 'complete' } as Document,
    });

    expect(attempted).toBe(true);
    expect(register).toHaveBeenCalledWith('/sw.js', { scope: '/' });
  });

  it('waits for the load event when the document is still loading', () => {
    const { container, register } = fakeContainer();
    const listeners = new Map<string, () => void>();
    const windowRef = {
      addEventListener: (type: string, listener: () => void) => listeners.set(type, listener),
    } as unknown as Window;

    registerServiceWorker({
      dev: false,
      container,
      baseUrl: '/app/',
      documentRef: { readyState: 'loading' } as Document,
      windowRef,
    });

    expect(register).not.toHaveBeenCalled();
    listeners.get('load')?.();
    expect(register).toHaveBeenCalledWith('/app/sw.js', { scope: '/app/' });
  });

  it('swallows registration failures', async () => {
    const register = vi.fn(async () => {
      throw new Error('unsupported');
    });

    expect(() =>
      registerServiceWorker({
        dev: false,
        container: { register },
        documentRef: { readyState: 'complete' } as Document,
      }),
    ).not.toThrow();
    await Promise.resolve();
  });
});

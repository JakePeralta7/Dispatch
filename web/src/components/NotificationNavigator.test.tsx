import { act, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { NotificationNavigator } from './NotificationNavigator';

function LocationProbe() {
  const location = useLocation();
  return <div>{`${location.pathname}${location.search}`}</div>;
}

function installServiceWorkerStub() {
  const listeners = new Map<string, (event: MessageEvent) => void>();
  const serviceWorker = {
    addEventListener: vi.fn((type: string, handler: (event: MessageEvent) => void) => {
      listeners.set(type, handler);
    }),
    removeEventListener: vi.fn((type: string) => {
      listeners.delete(type);
    }),
  };
  Object.defineProperty(navigator, 'serviceWorker', {
    configurable: true,
    value: serviceWorker,
  });
  return {
    serviceWorker,
    dispatch: (data: unknown) => {
      const handler = listeners.get('message');
      act(() => handler?.(new MessageEvent('message', { data })));
    },
  };
}

afterEach(() => {
  Reflect.deleteProperty(navigator, 'serviceWorker');
});

function renderAt(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <NotificationNavigator />
      <Routes>
        <Route path="*" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('NotificationNavigator', () => {
  it('navigates to a task deep link posted by the service worker', () => {
    const stub = installServiceWorkerStub();
    renderAt('/');

    stub.dispatch({ type: 'dispatch:notification-navigate', url: '/projects/1?task=2' });

    expect(screen.getByText('/projects/1?task=2')).toBeInTheDocument();
  });

  it('sanitizes an untrusted URL and ignores unrelated messages', () => {
    const stub = installServiceWorkerStub();
    renderAt('/');

    stub.dispatch({ type: 'something-else', url: '/projects/9' });
    expect(screen.getByText('/')).toBeInTheDocument();

    stub.dispatch({ type: 'dispatch:notification-navigate', url: 'https://evil.example/x' });
    expect(screen.getByText('/inbox')).toBeInTheDocument();
  });

  it('unsubscribes its message listener on unmount', () => {
    const stub = installServiceWorkerStub();
    const view = renderAt('/');

    view.unmount();

    expect(stub.serviceWorker.removeEventListener).toHaveBeenCalledWith(
      'message',
      expect.any(Function),
    );
  });
});

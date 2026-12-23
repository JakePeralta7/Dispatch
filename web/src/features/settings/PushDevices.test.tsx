import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../../api/hooks';
import { installFetchStub, parseBody, setCsrfCookie } from '../../test/fetchStub';
import { PushDevices } from './PushDevices';

function keyBuffer(bytes: number[]): ArrayBuffer {
  return Uint8Array.from(bytes).buffer;
}

const subscriptionRow = {
  id: 7,
  endpoint_origin: 'http://127.0.0.1:9',
  device_label: 'Browser',
  user_agent: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  last_used_at: null,
};

function installPushEnv(options: { registration?: unknown; permission?: NotificationPermission }) {
  Object.defineProperty(window, 'PushManager', {
    configurable: true,
    value: function PushManager() {},
  });
  Object.defineProperty(window, 'Notification', {
    configurable: true,
    value: {
      permission: options.permission ?? 'default',
      requestPermission: vi.fn(async () => options.permission ?? 'granted'),
    },
  });
  Object.defineProperty(navigator, 'serviceWorker', {
    configurable: true,
    value: { getRegistration: vi.fn(async () => options.registration ?? null) },
  });
}

function renderDevices() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <PushDevices />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  setCsrfCookie(null);
});

afterEach(() => {
  vi.unstubAllGlobals();
  Reflect.deleteProperty(window, 'PushManager');
  Reflect.deleteProperty(window, 'Notification');
  Reflect.deleteProperty(navigator, 'serviceWorker');
});

describe('PushDevices', () => {
  it('explains when the administrator has not enabled web push', async () => {
    installFetchStub({
      '/push/config': () => ({ body: { enabled: false, public_key: null } }),
    });
    renderDevices();

    expect(await screen.findByText(/not enabled by your administrator/)).toBeInTheDocument();
  });

  it('falls back when the browser has no Push API', async () => {
    Object.defineProperty(window, 'Notification', {
      configurable: true,
      value: { permission: 'default', requestPermission: vi.fn() },
    });
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: { getRegistration: vi.fn(async () => null) },
    });
    installFetchStub({
      '/push/config': () => ({ body: { enabled: true, public_key: 'aGVsbG8' } }),
      '/push/subscriptions': () => ({ body: { items: [] } }),
    });
    renderDevices();

    expect(await screen.findByText(/no Push API support/)).toBeInTheDocument();
  });

  it('warns when notifications are blocked', async () => {
    installPushEnv({ permission: 'denied', registration: {} });
    installFetchStub({
      '/push/config': () => ({ body: { enabled: true, public_key: 'aGVsbG8' } }),
      '/push/subscriptions': () => ({ body: { items: [] } }),
    });
    renderDevices();

    expect(await screen.findByText(/Notifications are blocked for this site/)).toBeInTheDocument();
  });

  it('subscribes this device and posts the subscription', async () => {
    const subscription = {
      endpoint: 'http://127.0.0.1:9/push/abc',
      toJSON: () => ({ keys: { p256dh: 'client-key', auth: 'client-auth' } }),
      options: { applicationServerKey: keyBuffer([104, 101, 108, 108, 111]) },
      unsubscribe: vi.fn(async () => true),
    };
    const subscribe = vi.fn(async () => subscription);
    const registration = {
      pushManager: { getSubscription: vi.fn(async () => null), subscribe },
    };
    installPushEnv({ registration });
    const posted: Record<string, unknown>[] = [];
    installFetchStub({
      '/push/config': () => ({ body: { enabled: true, public_key: 'aGVsbG8' } }),
      '/push/subscriptions': (init) => {
        if (init.method === 'POST') {
          posted.push(parseBody(init));
          return { body: subscriptionRow };
        }
        return { body: { items: [subscriptionRow] } };
      },
    });
    renderDevices();

    fireEvent.click(await screen.findByRole('button', { name: 'Enable push on this device' }));

    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({
      endpoint: 'http://127.0.0.1:9/push/abc',
      keys: { p256dh: 'client-key', auth: 'client-auth' },
    });
    expect(await screen.findByRole('button', { name: 'Disable on this device' })).toBeVisible();
    // The device list's Remove action is labelled with the device, not a bare
    // "Remove" repeated once per row.
    expect(await screen.findByRole('button', { name: 'Remove Browser' })).toBeVisible();
  });

  it('unsubscribes the browser and deletes the endpoint by header', async () => {
    const unsubscribe = vi.fn(async () => true);
    const existing = {
      endpoint: 'http://127.0.0.1:9/push/abc',
      options: { applicationServerKey: keyBuffer([104, 101, 108, 108, 111]) },
      unsubscribe,
    };
    const registration = {
      pushManager: { getSubscription: vi.fn(async () => existing), subscribe: vi.fn() },
    };
    installPushEnv({ registration });
    let deletedHeader: string | null = null;
    installFetchStub({
      '/push/config': () => ({ body: { enabled: true, public_key: 'aGVsbG8' } }),
      '/push/subscriptions': (init) => {
        if (init.method === 'DELETE') {
          deletedHeader = new Headers(init.headers).get('X-Push-Endpoint');
          return { body: {} };
        }
        return { body: { items: [subscriptionRow] } };
      },
    });
    renderDevices();

    fireEvent.click(await screen.findByRole('button', { name: 'Disable on this device' }));

    await waitFor(() => expect(unsubscribe).toHaveBeenCalled());
    await waitFor(() => expect(deletedHeader).toBe('http://127.0.0.1:9/push/abc'));
    expect(await screen.findByRole('button', { name: 'Enable push on this device' })).toBeVisible();
  });
});

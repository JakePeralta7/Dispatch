import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  defaultDeviceLabel,
  detectPushEnvironment,
  PushPermissionError,
  pushUnsupportedReason,
  sanitizeNotificationUrl,
  subscribeToPush,
  subscriptionPayload,
  unsubscribeFromPush,
  urlBase64ToUint8Array,
} from './push';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('push helpers', () => {
  it('decodes the unpadded base64url VAPID key', () => {
    // "hello" in base64url, unpadded.
    expect([...urlBase64ToUint8Array('aGVsbG8')]).toEqual([104, 101, 108, 108, 111]);
    // URL-safe alphabet maps back to standard base64 before decoding.
    expect([...urlBase64ToUint8Array('-_8')]).toEqual([251, 255]);
  });

  it('accepts only same-origin absolute paths for notification deep links', () => {
    expect(sanitizeNotificationUrl('/projects/1?task=2')).toBe('/projects/1?task=2');
    expect(sanitizeNotificationUrl('/inbox#top')).toBe('/inbox#top');
    for (const unsafe of [
      'https://evil.example/x',
      '//evil.example/x',
      'javascript:alert(1)',
      'projects/1',
      '/a\\b',
      '/a\nb',
      undefined,
      null,
      42,
    ]) {
      expect(sanitizeNotificationUrl(unsafe)).toBe('/inbox');
    }
  });

  it('labels common devices and falls back to Browser', () => {
    expect(defaultDeviceLabel('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)')).toBe('iPhone');
    expect(defaultDeviceLabel('Mozilla/5.0 (Linux; Android 15)')).toBe('Android device');
    expect(defaultDeviceLabel('Mozilla/5.0 (Windows NT 10.0)')).toBe('Windows PC');
    expect(defaultDeviceLabel('something-else')).toBe('Browser');
  });

  it('reports exactly which push prerequisite is missing', () => {
    expect(pushUnsupportedReason({})).toBeNull();
    expect(pushUnsupportedReason({ secureContext: false })).toBe('insecure');
    expect(pushUnsupportedReason({ serviceWorker: false })).toBe('service-worker');
    expect(pushUnsupportedReason({ pushManager: false })).toBe('push-manager');
    expect(pushUnsupportedReason({ notification: false })).toBe('notification');
    expect(detectPushEnvironment().pushManager).toBe(false); // jsdom has no Push API
  });

  it('extracts only complete subscription payloads', () => {
    const complete = {
      endpoint: 'https://push.example/abc',
      toJSON: () => ({ keys: { p256dh: 'key', auth: 'secret' } }),
    } as unknown as PushSubscription;
    expect(subscriptionPayload(complete)).toEqual({
      endpoint: 'https://push.example/abc',
      keys: { p256dh: 'key', auth: 'secret' },
    });
    const incomplete = {
      endpoint: 'https://push.example/abc',
      toJSON: () => ({ keys: { auth: 'secret' } }),
    } as unknown as PushSubscription;
    expect(subscriptionPayload(incomplete)).toBeNull();
  });

  it('refuses to subscribe when permission is denied', async () => {
    vi.stubGlobal('Notification', { requestPermission: vi.fn(async () => 'denied') });
    const subscribe = vi.fn();
    const registration = {
      pushManager: { getSubscription: vi.fn(), subscribe },
    } as unknown as ServiceWorkerRegistration;

    await expect(subscribeToPush(registration, 'aGVsbG8')).rejects.toBeInstanceOf(
      PushPermissionError,
    );
    expect(subscribe).not.toHaveBeenCalled();
  });

  it('reuses an existing subscription instead of creating a second', async () => {
    vi.stubGlobal('Notification', { requestPermission: vi.fn(async () => 'granted') });
    const existing = { endpoint: 'https://push.example/abc' } as unknown as PushSubscription;
    const subscribe = vi.fn();
    const registration = {
      pushManager: { getSubscription: vi.fn(async () => existing), subscribe },
    } as unknown as ServiceWorkerRegistration;

    await expect(subscribeToPush(registration, 'aGVsbG8')).resolves.toBe(existing);
    expect(subscribe).not.toHaveBeenCalled();
  });

  it('subscribes with the decoded application server key', async () => {
    vi.stubGlobal('Notification', { requestPermission: vi.fn(async () => 'granted') });
    const created = { endpoint: 'https://push.example/new' } as unknown as PushSubscription;
    const subscribe = vi.fn(async (_options: PushSubscriptionOptionsInit) => created);
    const registration = {
      pushManager: { getSubscription: vi.fn(async () => null), subscribe },
    } as unknown as ServiceWorkerRegistration;

    await expect(subscribeToPush(registration, 'aGVsbG8')).resolves.toBe(created);
    expect(subscribe).toHaveBeenCalledWith({
      userVisibleOnly: true,
      applicationServerKey: expect.any(Uint8Array),
    });
    const options = subscribe.mock.calls[0]?.[0] as { applicationServerKey: Uint8Array };
    expect([...options.applicationServerKey]).toEqual([104, 101, 108, 108, 111]);
  });

  it('unsubscribes through the browser subscription', async () => {
    const unsubscribe = vi.fn(async () => true);
    await expect(unsubscribeFromPush({ unsubscribe })).resolves.toBe(true);
    expect(unsubscribe).toHaveBeenCalled();
  });
});

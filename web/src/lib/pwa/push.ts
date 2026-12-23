/**
 * Web Push subscription helpers for the installable app.
 *
 * The server owns VAPID keys and delivery; the page only asks permission,
 * subscribes through the service worker registration and hands the endpoint
 * plus its two client keys to `/api/v1/push/subscriptions`. Everything here
 * is a progressive enhancement: unsupported or denied browsers keep the app
 * fully usable, and nothing is ever queued for later while offline.
 */

export interface PushEnvironment {
  serviceWorker?: boolean;
  pushManager?: boolean;
  notification?: boolean;
  secureContext?: boolean;
}

/** Why push is unavailable, or null when every prerequisite is present. */
export type PushUnsupportedReason =
  'insecure' | 'service-worker' | 'push-manager' | 'notification' | null;

/**
 * Web Push needs a secure context (or localhost), a service worker, the
 * Push API and the Notification API. iOS additionally requires the app to
 * be installed on the Home Screen, which the API cannot detect.
 */
export function pushUnsupportedReason(env: PushEnvironment): PushUnsupportedReason {
  if (env.secureContext === false) return 'insecure';
  if (env.serviceWorker === false) return 'service-worker';
  if (env.pushManager === false) return 'push-manager';
  if (env.notification === false) return 'notification';
  return null;
}

/** Read the live browser environment (safe in jsdom and during SSR). */
export function detectPushEnvironment(): PushEnvironment {
  if (typeof window === 'undefined' || typeof navigator === 'undefined') {
    return {
      serviceWorker: false,
      pushManager: false,
      notification: false,
      secureContext: false,
    };
  }
  return {
    serviceWorker: 'serviceWorker' in navigator,
    pushManager: 'PushManager' in window,
    notification: 'Notification' in window,
    secureContext: window.isSecureContext !== false,
  };
}

/** Decode the manifest's base64url VAPID key into the bytes the browser wants. */
export function urlBase64ToUint8Array(value: string): Uint8Array<ArrayBuffer> {
  const padding = '='.repeat((4 - (value.length % 4)) % 4);
  const normalized = (value + padding).replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(normalized);
  const bytes = new Uint8Array(new ArrayBuffer(raw.length));
  for (let index = 0; index < raw.length; index += 1) {
    bytes[index] = raw.charCodeAt(index);
  }
  return bytes;
}

/**
 * Only a same-origin absolute path may be opened from a notification.
 * Anything else (another origin, a scheme, a backslash trick) falls back to
 * the inbox, so a forged payload cannot navigate the app elsewhere.
 */
export function sanitizeNotificationUrl(url: unknown): string {
  const fallback = '/inbox';
  if (typeof url !== 'string' || !url.startsWith('/') || url.startsWith('//')) return fallback;
  if (url.includes('\\') || [...url].some((char) => char.charCodeAt(0) < 0x20)) return fallback;
  try {
    const parsed = new URL(url, 'https://dispatch.invalid');
    if (parsed.origin !== 'https://dispatch.invalid') return fallback;
    // Dot segments are normalized by URL parsing: `/..//evil.com` becomes a
    // pathname of `//evil.com`, which a browser would treat as another
    // origin. Require exactly one leading slash after normalization.
    if (!parsed.pathname.startsWith('/') || parsed.pathname.startsWith('//')) {
      return fallback;
    }
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return fallback;
  }
}

/** Short, human label for the device list (the server stores it per endpoint). */
export function defaultDeviceLabel(userAgent: string): string {
  if (/iPhone/i.test(userAgent)) return 'iPhone';
  if (/iPad/i.test(userAgent)) return 'iPad';
  if (/Android/i.test(userAgent)) return 'Android device';
  if (/Macintosh|Mac OS X/i.test(userAgent)) return 'Mac';
  if (/Windows/i.test(userAgent)) return 'Windows PC';
  if (/Linux/i.test(userAgent)) return 'Linux device';
  return 'Browser';
}

export interface PushSubscriptionPayload {
  endpoint: string;
  keys: { p256dh: string; auth: string };
}

/** The API payload for a subscription, or null when the browser omitted keys. */
export function subscriptionPayload(
  subscription: Pick<PushSubscription, 'endpoint' | 'toJSON'>,
): PushSubscriptionPayload | null {
  const json = subscription.toJSON();
  const p256dh = json.keys?.p256dh;
  const auth = json.keys?.auth;
  if (!subscription.endpoint || !p256dh || !auth) return null;
  return { endpoint: subscription.endpoint, keys: { p256dh, auth } };
}

export class PushPermissionError extends Error {
  readonly permission: NotificationPermission;

  constructor(permission: NotificationPermission) {
    super(`Notification permission is ${permission}.`);
    this.name = 'PushPermissionError';
    this.permission = permission;
  }
}

/** Whether a subscription's pinned key equals the server's current key. */
export function matchesApplicationServerKey(
  existing: ArrayBuffer | null | undefined,
  expected: Uint8Array<ArrayBuffer>,
): boolean {
  if (!existing) return false;
  const bytes = new Uint8Array(existing);
  if (bytes.length !== expected.length) return false;
  return bytes.every((byte, index) => byte === expected[index]);
}

/**
 * Ask permission and subscribe this browser. An existing subscription is
 * reused only when it is bound to the server's current VAPID key; after a key
 * rotation it is unsubscribed first, otherwise pushes would be silently
 * rejected while the UI still said "enabled". Throws PushPermissionError when
 * the user declines.
 */
export async function subscribeToPush(
  registration: Pick<ServiceWorkerRegistration, 'pushManager'>,
  applicationServerKey: string,
): Promise<PushSubscription> {
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') throw new PushPermissionError(permission);
  const key = urlBase64ToUint8Array(applicationServerKey);
  const existing = await registration.pushManager.getSubscription();
  if (existing) {
    if (matchesApplicationServerKey(existing.options.applicationServerKey, key)) return existing;
    await existing.unsubscribe();
  }
  return registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: key,
  });
}

/** The browser's current subscription for this origin, if any. */
export async function currentPushSubscription(
  registration: Pick<ServiceWorkerRegistration, 'pushManager'>,
): Promise<PushSubscription | null> {
  return registration.pushManager.getSubscription();
}

/** Drop the browser subscription (the API row is deleted separately). */
export async function unsubscribeFromPush(
  subscription: Pick<PushSubscription, 'unsubscribe'>,
): Promise<boolean> {
  return subscription.unsubscribe();
}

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
  if (typeof url !== 'string' || !url.startsWith('/') || url.startsWith('//')) return '/inbox';
  if (url.includes('\\') || [...url].some((char) => char.charCodeAt(0) < 0x20)) return '/inbox';
  try {
    const parsed = new URL(url, 'https://dispatch.invalid');
    if (parsed.origin !== 'https://dispatch.invalid') return '/inbox';
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return '/inbox';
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

/**
 * Ask permission and subscribe this browser, reusing an existing
 * subscription. Throws PushPermissionError when the user declines.
 */
export async function subscribeToPush(
  registration: Pick<ServiceWorkerRegistration, 'pushManager'>,
  applicationServerKey: string,
): Promise<PushSubscription> {
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') throw new PushPermissionError(permission);
  const existing = await registration.pushManager.getSubscription();
  if (existing) return existing;
  return registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: urlBase64ToUint8Array(applicationServerKey),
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

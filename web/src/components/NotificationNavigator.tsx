import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { sanitizeNotificationUrl } from '../lib/pwa/push';

/**
 * Deep-link handler for notification clicks: when the service worker focuses
 * an open window it posts `dispatch:notification-navigate` with the target
 * path. The URL came from a push payload, so it is untrusted and sanitized
 * again here (same rule as the worker) before it reaches the router.
 */
export function NotificationNavigator() {
  const navigate = useNavigate();

  useEffect(() => {
    if (typeof navigator === 'undefined' || !('serviceWorker' in navigator)) return;
    // Captured once: the container must stay reachable for cleanup even if
    // the environment (or a test) later replaces navigator.serviceWorker.
    const container = navigator.serviceWorker;
    const onMessage = (event: MessageEvent) => {
      const data = event.data as { type?: unknown; url?: unknown } | null;
      if (data?.type !== 'dispatch:notification-navigate') return;
      navigate(sanitizeNotificationUrl(data.url));
    };
    container.addEventListener('message', onMessage);
    return () => container.removeEventListener('message', onMessage);
  }, [navigate]);

  return null;
}

import { Alert, Badge, Button, Skeleton } from '@ui';
import { useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  usePushConfig,
  usePushSubscriptions,
  useRemovePushSubscription,
  useSubscribePush,
} from '../../api/hooks';
import {
  currentPushSubscription,
  defaultDeviceLabel,
  detectPushEnvironment,
  PushPermissionError,
  pushUnsupportedReason,
  subscribeToPush,
  subscriptionPayload,
  unsubscribeFromPush,
} from '../../lib/pwa/push';
import { formatRelativeTime } from '../shared/dates';

const UNSUPPORTED_COPY = {
  insecure: 'Push needs HTTPS (or localhost). Open Dispatch over a secure connection.',
  'service-worker': 'This browser has no service worker support, so push cannot work here.',
  'push-manager': 'This browser has no Push API support.',
  notification: 'This browser has no Notification API support.',
} as const;

/**
 * Per-device web-push controls (Phase 1 PWA): enable/disable this browser and
 * review the account's registered devices. Every action is online-only by
 * nature -- a push subscription is a server-side capability, never queued.
 */
export function PushDevices() {
  const config = usePushConfig();
  const subscriptions = usePushSubscriptions(config.data?.enabled === true);
  const subscribe = useSubscribePush();
  const remove = useRemovePushSubscription();
  const reason = useMemo(() => pushUnsupportedReason(detectPushEnvironment()), []);
  const [registration, setRegistration] = useState<ServiceWorkerRegistration | null>(null);
  const [currentEndpoint, setCurrentEndpoint] = useState<string | null>(null);
  const [permission, setPermission] = useState<NotificationPermission | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (reason !== null || typeof Notification === 'undefined') return;
    setPermission(Notification.permission);
    void navigator.serviceWorker
      .getRegistration()
      .then(async (found) => {
        setRegistration(found ?? null);
        if (found) {
          const subscription = await currentPushSubscription(found);
          setCurrentEndpoint(subscription?.endpoint ?? null);
        }
      })
      .catch(() => setRegistration(null));
  }, [reason]);

  const enable = async () => {
    const publicKey = config.data?.public_key;
    if (!registration || !publicKey) return;
    setBusy(true);
    try {
      const subscription = await subscribeToPush(registration, publicKey);
      const payload = subscriptionPayload(subscription);
      if (!payload) {
        toast.error('This browser returned an incomplete push subscription.');
        return;
      }
      await subscribe.mutateAsync({
        ...payload,
        device_label: defaultDeviceLabel(navigator.userAgent),
        user_agent: navigator.userAgent,
      });
      setCurrentEndpoint(subscription.endpoint);
      setPermission(Notification.permission);
      toast.success('Push notifications enabled on this device');
    } catch (error) {
      if (error instanceof PushPermissionError) {
        setPermission(error.permission);
        toast.error('Notifications were not allowed. Enable them in the browser settings.');
      } else {
        toast.error(errorMessage(error, 'Could not enable push notifications.'));
      }
    } finally {
      setBusy(false);
    }
  };

  const disable = async () => {
    if (!registration) return;
    setBusy(true);
    try {
      const subscription = await currentPushSubscription(registration);
      if (subscription) {
        await unsubscribeFromPush(subscription);
        await remove.mutateAsync({ endpoint: subscription.endpoint });
      }
      setCurrentEndpoint(null);
      toast.success('Push notifications disabled on this device');
    } catch (error) {
      toast.error(errorMessage(error, 'Could not disable push notifications.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      aria-labelledby="notification-push"
      className="space-y-4 rounded-lg border border-border bg-bg-surface p-4 sm:p-6"
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="notification-push" className="text-section-title text-fg">
          Push notifications
        </h2>
        {currentEndpoint ? <Badge variant="success">This device</Badge> : null}
      </div>
      <p className="text-small text-fg-muted">
        Background alerts on this device, even when Dispatch is closed. Messages carry only a
        generic summary and open the related task; the push service never sees task titles or
        comment text.
      </p>

      {config.isLoading ? <Skeleton lines={2} /> : null}

      {config.data?.enabled === false ? (
        <p className="text-small text-fg-muted">
          Web push is not enabled by your administrator. In-app notifications and email still work.
        </p>
      ) : null}

      {reason !== null ? (
        <Alert variant="info">{UNSUPPORTED_COPY[reason]}</Alert>
      ) : config.data?.enabled ? (
        <>
          {permission === 'denied' ? (
            <Alert variant="warning" role="alert">
              Notifications are blocked for this site. Allow them in the browser settings, then try
              again.
            </Alert>
          ) : null}
          {registration === null ? (
            <p className="text-small text-fg-muted">
              Push is available in the installed app (or any tab with the service worker active).
              Install Dispatch from the browser menu first.
            </p>
          ) : (
            <div className="flex flex-wrap gap-2">
              {currentEndpoint ? (
                <Button
                  type="button"
                  variant="danger-outline"
                  className="touch-target"
                  onClick={() => void disable()}
                  loading={busy}
                >
                  Disable on this device
                </Button>
              ) : (
                <Button
                  type="button"
                  className="touch-target"
                  onClick={() => void enable()}
                  loading={busy || subscribe.isPending}
                >
                  Enable push on this device
                </Button>
              )}
            </div>
          )}
        </>
      ) : null}

      {subscriptions.data && subscriptions.data.items.length > 0 ? (
        <div className="space-y-2">
          <h3 className="text-sm font-medium text-fg-muted">Registered devices</h3>
          <ul className="divide-y divide-border rounded-md border border-border">
            {subscriptions.data.items.map((device) => (
              <li key={device.id} className="flex flex-wrap items-center gap-2 px-3 py-2">
                <span className="min-w-0 truncate text-fg">
                  {device.device_label ?? 'Browser'}
                  <span className="text-caption text-fg-muted"> · {device.endpoint_origin}</span>
                </span>
                <span className="text-caption text-fg-muted">
                  {device.last_used_at
                    ? `Last used ${formatRelativeTime(device.last_used_at)}`
                    : `Added ${formatRelativeTime(device.created_at)}`}
                </span>
                <Button
                  type="button"
                  variant="danger-outline"
                  size="sm"
                  aria-label={`Remove ${device.device_label ?? device.endpoint_origin}`}
                  className="ms-auto touch-target"
                  loading={
                    remove.isPending &&
                    remove.variables !== undefined &&
                    'id' in remove.variables &&
                    remove.variables.id === device.id
                  }
                  onClick={() =>
                    remove.mutate(
                      { id: device.id },
                      {
                        onSuccess: () => toast.success('Device removed'),
                        onError: (error) =>
                          toast.error(errorMessage(error, 'Could not remove the device.')),
                      },
                    )
                  }
                >
                  Remove
                </Button>
              </li>
            ))}
          </ul>
          <p className="text-caption text-fg-faint">
            Removing a device stops its pushes. To forget the subscription entirely, also disable it
            on that device.
          </p>
        </div>
      ) : null}
    </section>
  );
}

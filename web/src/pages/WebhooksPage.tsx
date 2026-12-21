import {
  Alert,
  Badge,
  Button,
  ConfirmDialog,
  CopyButton,
  EmptyState,
  ErrorState,
  FormField,
  PageLayout,
  Skeleton,
} from '@ui';
import { ArrowLeft, RefreshCw, Send, Trash2 } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  useCreateWebhook,
  useDeleteWebhook,
  useProject,
  useReplayWebhookDelivery,
  useRotateWebhookSecret,
  useTestWebhook,
  useUpdateWebhook,
  useWebhookDeliveries,
  useWebhookDelivery,
  useWebhooks,
  type WebhookDeliveryRead,
  type WebhookSubscriptionCreatePayload,
  type WebhookSubscriptionPatchPayload,
  type WebhookSubscriptionRead,
} from '../api/hooks';
import { formatDateTime } from '../features/shared/dates';
import { WEBHOOK_EVENT_TYPES } from '../features/webhooks';

type PendingAction = { kind: 'delete' | 'rotate'; webhook: WebhookSubscriptionRead };

const DELIVERY_PAGE_SIZE = 50;

function DeliveryStatus({ delivery }: { delivery: WebhookDeliveryRead }) {
  if (delivery.status === 'succeeded') return <Badge variant="success">Delivered</Badge>;
  if (delivery.status === 'dead_letter') return <Badge variant="danger">Dead letter</Badge>;
  return <Badge variant="warning">Pending</Badge>;
}

/**
 * Project webhook settings (E10): subscription management (URL, event
 * selection, active flag, secret rotation) and the delivery log with replay.
 * Every endpoint is project-admin scoped; the page states that instead of
 * pretending to work for viewers/members.
 */
export function WebhooksPage() {
  const params = useParams();
  const parsedId = Number(params.projectId);
  const projectId = Number.isInteger(parsedId) && parsedId > 0 ? parsedId : null;
  const project = useProject(projectId);
  // Webhook routes are project-admin scoped: don't fire the queries (and a
  // guaranteed 403/404) for roles that cannot use them.
  const role = project.data?.role;
  const canManage = role === 'owner' || role === 'admin';
  const webhooks = useWebhooks(projectId, canManage);
  const createWebhook = useCreateWebhook(projectId ?? -1);
  const updateWebhook = useUpdateWebhook(projectId ?? -1);
  const rotateSecret = useRotateWebhookSecret(projectId ?? -1);
  const testWebhook = useTestWebhook(projectId ?? -1);
  const deleteWebhook = useDeleteWebhook(projectId ?? -1);
  const [url, setUrl] = useState('');
  const [selectedEvents, setSelectedEvents] = useState<Set<string>>(
    () => new Set(['task.created', 'task.updated', 'comment.created']),
  );
  const [editing, setEditing] = useState<WebhookSubscriptionRead | null>(null);
  const [secretShown, setSecretShown] = useState<{ secret: string; url: string } | null>(null);
  const [logWebhookId, setLogWebhookId] = useState<number | null>(null);
  const [deliveryPage, setDeliveryPage] = useState(0);
  const [deliveryDetailId, setDeliveryDetailId] = useState<number | null>(null);
  const [pending, setPending] = useState<PendingAction | null>(null);
  const deliveries = useWebhookDeliveries(projectId ?? -1, logWebhookId, {
    page: deliveryPage,
    limit: DELIVERY_PAGE_SIZE,
    enabled: canManage,
  });
  const deliveryDetail = useWebhookDelivery(projectId ?? -1, logWebhookId, deliveryDetailId);
  const replayDelivery = useReplayWebhookDelivery(projectId ?? -1, logWebhookId ?? -1);

  if (projectId === null) {
    return (
      <PageLayout title="Webhooks">
        <ErrorState error={new Error('Invalid project.')} title="Project not found" />
      </PageLayout>
    );
  }

  if (project.isError) {
    return (
      <PageLayout title="Webhooks">
        <ErrorState
          error={project.error}
          title="Unable to load this project"
          onRetry={() => void project.refetch()}
        />
      </PageLayout>
    );
  }

  const toggleEvent = (eventType: string) => {
    setSelectedEvents((current) => {
      const next = new Set(current);
      if (next.has(eventType)) next.delete(eventType);
      else next.add(eventType);
      return next;
    });
  };

  const resetForm = () => {
    setEditing(null);
    setUrl('');
    setSelectedEvents(new Set(['task.created', 'task.updated', 'comment.created']));
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (url.trim() === '' || selectedEvents.size === 0) return;
    const eventTypes = [...selectedEvents] as WebhookSubscriptionCreatePayload['event_types'];
    if (editing !== null) {
      updateWebhook.mutate(
        { webhookId: editing.id, payload: { url: url.trim(), event_types: eventTypes } },
        {
          onSuccess: () => {
            toast.success('Webhook updated');
            resetForm();
          },
          onError: (error) => toast.error(errorMessage(error, 'Could not update the webhook.')),
        },
      );
      return;
    }
    createWebhook.mutate(
      { url: url.trim(), event_types: eventTypes, is_active: true },
      {
        onSuccess: (created) => {
          setSecretShown({ secret: created.secret, url: created.url });
          resetForm();
          toast.success('Webhook created');
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not create the webhook.')),
      },
    );
  };

  const handleUpdate = (
    webhook: WebhookSubscriptionRead,
    payload: WebhookSubscriptionPatchPayload,
  ) => {
    updateWebhook.mutate(
      { webhookId: webhook.id, payload },
      {
        onSuccess: () => toast.success('Webhook updated'),
        onError: (error) => toast.error(errorMessage(error, 'Could not update the webhook.')),
      },
    );
  };

  const handleConfirmedAction = () => {
    if (pending === null) return;
    if (pending.kind === 'delete') {
      deleteWebhook.mutate(pending.webhook.id, {
        onSuccess: () => {
          toast.success('Webhook deleted');
          if (logWebhookId === pending.webhook.id) setLogWebhookId(null);
          setPending(null);
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not delete the webhook.')),
      });
      return;
    }
    rotateSecret.mutate(pending.webhook.id, {
      onSuccess: (rotated) => {
        setSecretShown({ secret: rotated.secret, url: rotated.url });
        toast.success('Signing secret rotated');
        setPending(null);
      },
      onError: (error) => toast.error(errorMessage(error, 'Could not rotate the secret.')),
    });
  };

  const webhookItems = webhooks.data?.items ?? [];

  return (
    <PageLayout
      maxWidth="xl"
      title="Webhooks"
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
          <Link
            to={`/projects/${projectId}`}
            className="inline-flex items-center gap-1 text-accent-600"
          >
            <ArrowLeft size={14} aria-hidden="true" />
            {project.data?.name ?? 'Back to project'}
          </Link>
          <span className="text-fg-muted">Outbound event subscriptions for this project.</span>
        </span>
      }
    >
      <div className="space-y-6">
        {!canManage ? (
          <Alert variant="warning" role="status">
            Project admins and owners manage webhooks. Your role in this project is{' '}
            <span className="font-medium">{role ?? 'unknown'}</span>.
          </Alert>
        ) : null}

        {canManage ? (
          <form
            onSubmit={handleSubmit}
            className="space-y-4 rounded-lg border border-border bg-bg-surface p-4"
            noValidate
            aria-label={editing ? 'Edit webhook' : 'Add webhook'}
          >
            <div className="flex flex-wrap items-end gap-3">
              <FormField
                id="webhook-url"
                label="Endpoint URL"
                autoComplete="off"
                placeholder="https://hooks.example.com/dispatch"
                value={url}
                onChange={setUrl}
                required
              />
              <Button
                type="submit"
                className="touch-target"
                disabled={url.trim() === '' || selectedEvents.size === 0}
                loading={createWebhook.isPending || updateWebhook.isPending}
              >
                {editing ? 'Save changes' : 'Add webhook'}
              </Button>
              {editing ? (
                <Button type="button" variant="ghost" className="touch-target" onClick={resetForm}>
                  Cancel edit
                </Button>
              ) : null}
            </div>
            <fieldset className="space-y-2">
              <legend className="text-small font-medium text-fg">Events</legend>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {WEBHOOK_EVENT_TYPES.map((eventType) => (
                  <label key={eventType} className="flex items-center gap-2 text-small text-fg">
                    <input
                      type="checkbox"
                      className="size-4 rounded border-border"
                      checked={selectedEvents.has(eventType)}
                      onChange={() => toggleEvent(eventType)}
                    />
                    <span className="font-mono">{eventType}</span>
                  </label>
                ))}
              </div>
            </fieldset>
            <p className="text-caption text-fg-muted">
              Private-network targets are rejected unless the operator allowlists them. Every
              request is signed with HMAC-SHA256 over the timestamp and body.
            </p>
          </form>
        ) : null}

        {secretShown !== null ? (
          <Alert variant="warning" role="status">
            <span className="flex flex-wrap items-center gap-3">
              <span>
                Signing secret for <span className="font-mono">{secretShown.url}</span> — copy it
                now, it is shown only once.
              </span>
              <code className="break-all rounded bg-bg-muted px-2 py-1 text-small">
                {secretShown.secret}
              </code>
              <CopyButton value={secretShown.secret} showLabel />
              <Button
                type="button"
                size="sm"
                variant="secondary"
                className="touch-target"
                onClick={() => setSecretShown(null)}
              >
                I&rsquo;ve saved it
              </Button>
            </span>
          </Alert>
        ) : null}

        {!canManage ? null : webhooks.isLoading ? (
          <Skeleton lines={3} />
        ) : webhooks.isError ? (
          <ErrorState
            error={webhooks.error}
            title="Unable to load webhooks"
            onRetry={() => void webhooks.refetch()}
          />
        ) : webhookItems.length === 0 ? (
          <EmptyState
            title="No webhooks yet"
            description="Subscribe an endpoint to task, comment, project or status events and Dispatch will POST signed JSON to it."
          />
        ) : (
          <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
            {webhookItems.map((webhook) => (
              <li key={webhook.id} className="space-y-3 px-4 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="break-all font-mono text-small text-fg">{webhook.url}</span>
                  <Badge variant={webhook.is_active ? 'success' : 'neutral'}>
                    {webhook.is_active ? 'Active' : 'Disabled'}
                  </Badge>
                  <Badge variant="neutral">secret set</Badge>
                  <span className="ms-auto flex flex-wrap items-center gap-2">
                    {canManage ? (
                      <>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          className="touch-target"
                          onClick={() => {
                            setEditing(webhook);
                            setUrl(webhook.url);
                            setSelectedEvents(new Set(webhook.event_types));
                          }}
                        >
                          Edit
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          className="touch-target"
                          onClick={() => handleUpdate(webhook, { is_active: !webhook.is_active })}
                          loading={updateWebhook.isPending}
                        >
                          {webhook.is_active ? 'Disable' : 'Enable'}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          className="touch-target"
                          onClick={() =>
                            testWebhook.mutate(webhook.id, {
                              onSuccess: () => {
                                setDeliveryPage(0);
                                setLogWebhookId(webhook.id);
                                toast.success('Test delivery queued');
                              },
                              onError: (error) =>
                                toast.error(errorMessage(error, 'Could not queue the test.')),
                            })
                          }
                          loading={testWebhook.isPending}
                        >
                          <Send size={14} aria-hidden="true" /> Send test
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          className="touch-target"
                          onClick={() => setPending({ kind: 'rotate', webhook })}
                        >
                          <RefreshCw size={14} aria-hidden="true" /> Rotate secret
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="danger-outline"
                          className="touch-target"
                          onClick={() => setPending({ kind: 'delete', webhook })}
                        >
                          <Trash2 size={14} aria-hidden="true" /> Delete
                        </Button>
                      </>
                    ) : null}
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="touch-target"
                      onClick={() => {
                        setDeliveryPage(0);
                        setDeliveryDetailId(null);
                        setLogWebhookId((current) => (current === webhook.id ? null : webhook.id));
                      }}
                    >
                      {logWebhookId === webhook.id ? 'Hide deliveries' : 'Delivery log'}
                    </Button>
                  </span>
                </div>
                <div className="flex flex-wrap gap-1">
                  {webhook.event_types.map((eventType) => (
                    <Badge key={eventType} variant="info">
                      {eventType}
                    </Badge>
                  ))}
                </div>

                {logWebhookId === webhook.id ? (
                  <div className="rounded-md border border-border bg-bg-muted p-3">
                    {deliveries.isLoading ? (
                      <Skeleton lines={2} />
                    ) : deliveries.isError ? (
                      <ErrorState
                        error={deliveries.error}
                        title="Unable to load deliveries"
                        onRetry={() => void deliveries.refetch()}
                      />
                    ) : (deliveries.data?.items ?? []).length === 0 ? (
                      <p className="text-small text-fg-muted">No deliveries yet.</p>
                    ) : (
                      <div className="overflow-x-auto">
                        <table className="w-full text-small">
                          <thead>
                            <tr className="text-left text-caption uppercase text-fg-muted">
                              <th className="px-2 py-1">Event</th>
                              <th className="px-2 py-1">Status</th>
                              <th className="px-2 py-1">Attempts</th>
                              <th className="px-2 py-1">Response</th>
                              <th className="px-2 py-1">Next attempt</th>
                              <th className="px-2 py-1">Created</th>
                              <th className="px-2 py-1">Actions</th>
                            </tr>
                          </thead>
                          <tbody>
                            {(deliveries.data?.items ?? []).map((delivery) => (
                              <tr key={delivery.id} className="border-t border-border align-top">
                                <td className="px-2 py-1 font-mono">{delivery.event_type}</td>
                                <td className="px-2 py-1">
                                  <DeliveryStatus delivery={delivery} />
                                </td>
                                <td className="px-2 py-1 tabular-nums">{delivery.attempt_count}</td>
                                <td className="px-2 py-1">
                                  {delivery.response_status ?? delivery.error ?? '—'}
                                </td>
                                <td className="px-2 py-1 text-fg-muted">
                                  {delivery.status === 'pending'
                                    ? formatDateTime(delivery.next_attempt_at)
                                    : '—'}
                                </td>
                                <td className="px-2 py-1 text-fg-muted">
                                  {formatDateTime(delivery.created_at)}
                                </td>
                                <td className="px-2 py-1">
                                  <span className="flex flex-wrap gap-1">
                                    <Button
                                      type="button"
                                      size="sm"
                                      variant="ghost"
                                      onClick={() =>
                                        setDeliveryDetailId((current) =>
                                          current === delivery.id ? null : delivery.id,
                                        )
                                      }
                                    >
                                      {deliveryDetailId === delivery.id ? 'Hide' : 'Payload'}
                                    </Button>
                                    <Button
                                      type="button"
                                      size="sm"
                                      variant="ghost"
                                      loading={replayDelivery.isPending}
                                      onClick={() =>
                                        replayDelivery.mutate(delivery.id, {
                                          onSuccess: () => toast.success('Delivery queued again'),
                                          onError: (error) =>
                                            toast.error(errorMessage(error, 'Could not replay.')),
                                        })
                                      }
                                    >
                                      Replay
                                    </Button>
                                  </span>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                    {deliveryDetailId !== null && deliveryDetail.data ? (
                      <div className="mt-2 space-y-2 rounded bg-bg-surface p-2">
                        <p className="text-caption text-fg-muted">
                          Status {deliveryDetail.data.status} · attempts{' '}
                          {deliveryDetail.data.attempt_count} · next attempt{' '}
                          {formatDateTime(deliveryDetail.data.next_attempt_at)}
                          {deliveryDetail.data.error
                            ? ` · error: ${deliveryDetail.data.error}`
                            : ''}
                        </p>
                        {deliveryDetail.data.response_body ? (
                          <div>
                            <p className="text-caption font-medium text-fg">Response body</p>
                            <pre className="max-h-32 overflow-auto text-caption">
                              {deliveryDetail.data.response_body}
                            </pre>
                          </div>
                        ) : null}
                        <div>
                          <p className="text-caption font-medium text-fg">Payload</p>
                          <pre className="max-h-64 overflow-auto text-caption">
                            {JSON.stringify(deliveryDetail.data.payload, null, 2)}
                          </pre>
                        </div>
                      </div>
                    ) : null}
                    <div className="mt-2 flex items-center justify-between gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        disabled={deliveryPage === 0}
                        onClick={() => {
                          setDeliveryDetailId(null);
                          setDeliveryPage((page) => Math.max(0, page - 1));
                        }}
                      >
                        Previous
                      </Button>
                      <span className="text-caption text-fg-muted">Page {deliveryPage + 1}</span>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        disabled={(deliveries.data?.items.length ?? 0) < DELIVERY_PAGE_SIZE}
                        onClick={() => {
                          setDeliveryDetailId(null);
                          setDeliveryPage((page) => page + 1);
                        }}
                      >
                        Next
                      </Button>
                    </div>
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>

      <ConfirmDialog
        open={pending !== null}
        title={pending?.kind === 'delete' ? 'Delete this webhook?' : 'Rotate this signing secret?'}
        description={
          pending?.kind === 'delete'
            ? 'Its delivery log is deleted too. Receivers stop getting events from it immediately.'
            : 'The old secret stops verifying new deliveries immediately. Update the receiver before sending again.'
        }
        confirmLabel={pending?.kind === 'delete' ? 'Delete webhook' : 'Rotate secret'}
        loading={deleteWebhook.isPending || rotateSecret.isPending}
        onConfirm={handleConfirmedAction}
        onCancel={() => setPending(null)}
        onOpenChange={(next) => {
          if (!next) setPending(null);
        }}
      />
    </PageLayout>
  );
}

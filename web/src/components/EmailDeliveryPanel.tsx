import { Badge, Button, Field, Input, Select, Skeleton } from '@ui';
import { useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  useEmailOutbox,
  useEmailStatus,
  useRetryEmailOutbox,
  useSendTestEmail,
} from '../api/hooks';

const OUTBOX_STATUSES = ['', 'pending', 'failed', 'dead_letter', 'sent', 'cancelled'] as const;

function statusVariant(status: string): 'success' | 'warning' | 'danger' | 'info' | 'neutral' {
  if (status === 'sent') return 'success';
  if (status === 'failed' || status === 'pending') return 'warning';
  if (status === 'dead_letter') return 'danger';
  if (status === 'cancelled') return 'neutral';
  return 'info';
}

/**
 * Admin email transport status, synchronous test send and outbox history
 * (E06). Rendered inside the instance-admin Settings page; the SMTP fields
 * themselves come from the registry-driven form above, and the password is
 * never shown here (only the write-only field's Configured badge).
 */
export function EmailDeliveryPanel() {
  const status = useEmailStatus();
  const [filter, setFilter] = useState('');
  const outbox = useEmailOutbox({ status: filter || undefined });
  const sendTest = useSendTestEmail();
  const retry = useRetryEmailOutbox();
  const [testAddress, setTestAddress] = useState('');

  return (
    <section
      aria-labelledby="email-delivery"
      className="space-y-5 rounded-lg border border-border bg-bg-surface p-4 sm:p-6"
    >
      <div className="space-y-1">
        <h2 id="email-delivery" className="text-section-title text-fg">
          Email delivery
        </h2>
        <p className="text-small text-fg-muted">
          Transport status, a test send and the durable outbox. Messages are delivered by the
          scheduler with retry/backoff; failures dead-letter here for inspection.
        </p>
      </div>

      {status.isLoading ? (
        <Skeleton lines={2} />
      ) : status.data ? (
        <div className="flex flex-wrap items-center gap-2 text-small">
          <Badge variant={status.data.enabled ? 'success' : 'neutral'}>
            {status.data.enabled ? 'Email enabled' : 'Email disabled'}
          </Badge>
          <Badge variant={status.data.configured ? 'success' : 'warning'}>
            {status.data.configured ? 'SMTP configured' : 'SMTP incomplete'}
          </Badge>
          <span className="text-fg-muted">From: {status.data.from_address}</span>
          <span className="text-fg-muted">Pending {status.data.pending}</span>
          <span className="text-fg-muted">Failed {status.data.failed}</span>
          <span className="text-fg-muted">Dead letter {status.data.dead_letter}</span>
          <span className="text-fg-muted">Sent {status.data.sent}</span>
        </div>
      ) : (
        <p className="text-small text-danger-700">Unable to load email status.</p>
      )}

      <div className="flex flex-wrap items-end gap-3">
        <Field
          id="email-test-address"
          label="Send a test email"
          hint="Leave empty to use your own account address."
        >
          <Input
            id="email-test-address"
            type="email"
            value={testAddress}
            onChange={(event) => setTestAddress(event.target.value)}
            autoComplete="off"
          />
        </Field>
        <Button
          type="button"
          className="touch-target"
          loading={sendTest.isPending}
          onClick={() =>
            sendTest.mutate(testAddress.trim() || undefined, {
              onSuccess: (result) => toast.success(`Test email sent to ${result.to_address}`),
              onError: (error) => toast.error(errorMessage(error, 'Could not send test email.')),
            })
          }
        >
          Send test
        </Button>
      </div>

      <div className="flex flex-wrap items-end justify-between gap-3">
        <label htmlFor="email-outbox-status" className="flex flex-col gap-1 text-sm text-fg-muted">
          <span>Outbox status</span>
          <Select
            id="email-outbox-status"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          >
            {OUTBOX_STATUSES.map((value) => (
              <option key={value} value={value}>
                {value === '' ? 'All messages' : value.replaceAll('_', ' ')}
              </option>
            ))}
          </Select>
        </label>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          className="touch-target"
          onClick={() => void outbox.refetch()}
          loading={outbox.isFetching}
        >
          Refresh
        </Button>
      </div>

      {outbox.isLoading ? (
        <Skeleton lines={3} />
      ) : (outbox.data?.items ?? []).length === 0 ? (
        <p className="text-small text-fg-muted">No messages in the outbox.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-start text-small">
            <caption className="sr-only">Recent email outbox messages</caption>
            <thead>
              <tr className="border-b border-border text-fg-muted">
                <th scope="col" className="p-2 text-start">
                  Subject
                </th>
                <th scope="col" className="p-2 text-start">
                  To
                </th>
                <th scope="col" className="p-2 text-start">
                  Status
                </th>
                <th scope="col" className="p-2 text-start">
                  Attempts
                </th>
                <th scope="col" className="p-2 text-start">
                  Last error
                </th>
                <th scope="col" className="p-2 text-start">
                  Action
                </th>
              </tr>
            </thead>
            <tbody>
              {(outbox.data?.items ?? []).map((message) => (
                <tr key={message.id} className="border-b border-border align-top">
                  <td className="p-2">
                    <span className="text-fg">{message.subject}</span>
                    <span className="block text-caption text-fg-faint">
                      {message.template_key} v{message.template_version}
                    </span>
                  </td>
                  <td className="p-2 text-fg-muted">{message.to_address}</td>
                  <td className="p-2">
                    <Badge variant={statusVariant(message.status)}>
                      {message.status.replaceAll('_', ' ')}
                    </Badge>
                  </td>
                  <td className="p-2 text-fg-muted">
                    {message.attempts}/{message.max_attempts}
                  </td>
                  <td className="max-w-64 p-2 text-fg-muted">{message.last_error ?? '--'}</td>
                  <td className="p-2">
                    {message.status === 'failed' || message.status === 'dead_letter' ? (
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        className="touch-target"
                        loading={retry.isPending && retry.variables === message.id}
                        onClick={() =>
                          retry.mutate(message.id, {
                            onSuccess: () => toast.success('Message requeued'),
                            onError: (error) =>
                              toast.error(errorMessage(error, 'Could not retry message.')),
                          })
                        }
                      >
                        Retry
                      </Button>
                    ) : (
                      <span className="text-fg-faint">--</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

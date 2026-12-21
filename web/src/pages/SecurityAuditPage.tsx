import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  FormField,
  Input,
  PageLayout,
  SelectField,
  Skeleton,
} from '@ui';
import { type FormEvent, useState } from 'react';
import { Navigate } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  downloadSecurityEvents,
  type SecurityEventFilters,
  useMe,
  useSecurityEvents,
} from '../api/hooks';
import { formatDateTime } from '../features/shared/dates';

const KNOWN_EVENT_TYPES = [
  'auth.login',
  'auth.logout',
  'auth.oidc_login',
  'auth.mfa_challenge',
  'auth.mfa_enroll',
  'auth.mfa_enable',
  'auth.mfa_disable',
  'auth.mfa_recovery_regenerate',
  'auth.password_change',
  'auth.password_reset_request',
  'auth.password_reset',
  'auth.invitation_accept',
  'admin.invitation_send',
  'session.revoke',
  'session.revoke_all',
  'token.create',
  'token.revoke',
  'settings.update',
  'admin.user_create',
  'admin.user_update',
  'admin.user_password_reset',
  'admin.mfa_reset',
];

function outcomeVariant(outcome: string): 'success' | 'danger' | 'warning' | 'neutral' {
  if (outcome === 'success') return 'success';
  if (outcome === 'failure') return 'danger';
  if (outcome === 'denied') return 'warning';
  return 'neutral';
}

function isoFromLocal(value: string): string | undefined {
  if (value === '') return undefined;
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? undefined : parsed.toISOString();
}

/** Instance-admin security audit browser with CSV/NDJSON export. */
export function SecurityAuditPage() {
  const me = useMe();
  const isAdmin = me.data?.is_instance_admin === true;

  const [eventType, setEventType] = useState('');
  const [outcome, setOutcome] = useState('');
  const [userId, setUserId] = useState('');
  const [actorId, setActorId] = useState('');
  const [since, setSince] = useState('');
  const [until, setUntil] = useState('');
  const [applied, setApplied] = useState<SecurityEventFilters>({});
  const [cursor, setCursor] = useState<number | undefined>(undefined);
  const [exporting, setExporting] = useState<'csv' | 'ndjson' | null>(null);

  const events = useSecurityEvents({ ...applied, before_id: cursor, limit: 50 });

  if (me.isLoading) {
    return (
      <PageLayout title="Security audit" maxWidth="lg">
        <Skeleton lines={4} />
      </PageLayout>
    );
  }
  if (!isAdmin) {
    return <Navigate to="/" replace />;
  }

  const applyFilters = (event: FormEvent) => {
    event.preventDefault();
    setCursor(undefined);
    setApplied({
      event_type: eventType.trim() || undefined,
      outcome: outcome || undefined,
      user_id: userId.trim() === '' ? undefined : Number(userId),
      actor_id: actorId.trim() === '' ? undefined : Number(actorId),
      since: isoFromLocal(since),
      until: isoFromLocal(until),
    });
  };

  const clearFilters = () => {
    setEventType('');
    setOutcome('');
    setUserId('');
    setActorId('');
    setSince('');
    setUntil('');
    setApplied({});
    setCursor(undefined);
  };

  const handleExport = async (format: 'csv' | 'ndjson') => {
    setExporting(format);
    try {
      await downloadSecurityEvents(format, applied);
      toast.success(`Exported ${format.toUpperCase()}`);
    } catch (error) {
      toast.error(errorMessage(error, 'Could not export the audit log.'));
    } finally {
      setExporting(null);
    }
  };

  const page = events.data;

  return (
    <PageLayout
      title="Security audit"
      subtitle="Authentication, MFA, session, token and administration events (instance admins only)"
      maxWidth="lg"
    >
      <div className="space-y-6">
        <form
          onSubmit={applyFilters}
          className="grid gap-3 rounded-lg border border-border bg-bg-surface p-4 sm:grid-cols-2 lg:grid-cols-3"
          noValidate
        >
          <SelectField
            id="audit-event-type"
            label="Event type"
            value={eventType}
            onChange={setEventType}
            options={[
              { value: '', label: 'Any event' },
              ...KNOWN_EVENT_TYPES.map((name) => ({ value: name, label: name })),
            ]}
          />
          <SelectField
            id="audit-outcome"
            label="Outcome"
            value={outcome}
            onChange={setOutcome}
            options={[
              { value: '', label: 'Any outcome' },
              { value: 'success', label: 'Success' },
              { value: 'failure', label: 'Failure' },
              { value: 'denied', label: 'Denied' },
              { value: 'info', label: 'Info' },
            ]}
          />
          <FormField
            id="audit-user-id"
            label="User id"
            autoComplete="off"
            value={userId}
            onChange={setUserId}
          />
          <FormField
            id="audit-actor-id"
            label="Actor id"
            autoComplete="off"
            value={actorId}
            onChange={setActorId}
          />
          <div className="space-y-1">
            <label htmlFor="audit-since" className="block text-sm font-medium text-fg-muted">
              Since
            </label>
            <Input
              id="audit-since"
              type="datetime-local"
              value={since}
              onChange={(event) => setSince(event.target.value)}
            />
          </div>
          <div className="space-y-1">
            <label htmlFor="audit-until" className="block text-sm font-medium text-fg-muted">
              Until
            </label>
            <Input
              id="audit-until"
              type="datetime-local"
              value={until}
              onChange={(event) => setUntil(event.target.value)}
            />
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <Button type="submit" className="touch-target">
              Apply filters
            </Button>
            <Button
              type="button"
              variant="secondary"
              className="touch-target"
              onClick={clearFilters}
            >
              Clear
            </Button>
          </div>
        </form>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-small text-fg-muted">
            {page ? `${page.items.length} event(s) on this page` : ' '}
          </span>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="touch-target"
              loading={exporting === 'csv'}
              onClick={() => void handleExport('csv')}
            >
              Export CSV
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="touch-target"
              loading={exporting === 'ndjson'}
              onClick={() => void handleExport('ndjson')}
            >
              Export NDJSON
            </Button>
          </div>
        </div>

        {events.isLoading ? (
          <Skeleton lines={5} />
        ) : events.isError ? (
          <ErrorState
            error={events.error}
            title="Unable to load security events"
            onRetry={() => void events.refetch()}
          />
        ) : !page || page.items.length === 0 ? (
          <EmptyState
            title="No security events"
            description="Events appear here as people sign in, change MFA, sessions, tokens or settings."
          />
        ) : (
          <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
            {page.items.map((event) => (
              <li key={event.id} className="space-y-1 px-4 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-small text-fg-muted">
                    {formatDateTime(event.created_at)}
                  </span>
                  <code className="rounded bg-bg-muted px-1.5 py-0.5 text-small">
                    {event.event_type}
                  </code>
                  <Badge variant={outcomeVariant(event.outcome)}>{event.outcome}</Badge>
                  {event.user_id !== null ? (
                    <span className="text-small text-fg-muted">user #{event.user_id}</span>
                  ) : null}
                  {event.actor_id !== null ? (
                    <span className="text-small text-fg-muted">actor #{event.actor_id}</span>
                  ) : null}
                  {event.ip_address ? (
                    <span className="text-small text-fg-faint">{event.ip_address}</span>
                  ) : null}
                </div>
                {Object.keys(event.detail).length > 0 ? (
                  <p className="break-all text-small text-fg-muted">
                    {JSON.stringify(event.detail)}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            disabled={cursor === undefined}
            onClick={() => setCursor(undefined)}
          >
            Newest
          </Button>
          <Button
            type="button"
            className="touch-target"
            disabled={page?.next_before_id === null || page?.next_before_id === undefined}
            onClick={() => setCursor(page?.next_before_id ?? undefined)}
          >
            Older events
          </Button>
        </div>
      </div>
    </PageLayout>
  );
}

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
import { type FormEvent, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  useDisableMfa,
  useEnrollMfa,
  useMe,
  useMfaStatus,
  useRegenerateRecoveryCodes,
  useRevokeAllSessions,
  useRevokeOtherSessions,
  useRevokeSession,
  useSessions,
  useVerifyMfaEnrollment,
} from '../api/hooks';
import { formatDateTime } from '../features/shared/dates';

type PendingRevoke = { kind: 'one'; id: number } | { kind: 'others' } | { kind: 'all' };

function RecoveryCodes({ codes }: { codes: string[] }) {
  const joined = codes.join('\n');
  return (
    <Alert variant="warning" role="status">
      <div className="space-y-2">
        <p>Save these recovery codes now. Each works once and they will never be shown again.</p>
        <pre className="rounded bg-bg-muted p-3 text-small">{joined}</pre>
        <div className="flex flex-wrap gap-2">
          <CopyButton value={joined} showLabel />
        </div>
      </div>
    </Alert>
  );
}

/** Account security: MFA enrollment/recovery plus session management. */
export function SecurityPage() {
  const navigate = useNavigate();
  const me = useMe();
  const hasPassword = me.data?.has_password !== false;
  const mfa = useMfaStatus();
  const sessions = useSessions();
  const enroll = useEnrollMfa();
  const verify = useVerifyMfaEnrollment();
  const disable = useDisableMfa();
  const regenerate = useRegenerateRecoveryCodes();
  const revoke = useRevokeSession();
  const revokeOthers = useRevokeOtherSessions();
  const revokeAll = useRevokeAllSessions();

  const [enrollment, setEnrollment] = useState<{ secret: string; provisioning_uri: string } | null>(
    null,
  );
  const [shownCodes, setShownCodes] = useState<string[] | null>(null);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [disableCode, setDisableCode] = useState('');
  const [regenCode, setRegenCode] = useState('');
  const [pendingRevoke, setPendingRevoke] = useState<PendingRevoke | null>(null);

  const status = mfa.data;
  const sessionItems = sessions.data?.items ?? [];

  const handleEnroll = () => {
    enroll.mutate(undefined, {
      onSuccess: (data) => {
        setEnrollment(data);
        setShownCodes(null);
      },
      onError: (error) => toast.error(errorMessage(error, 'Could not start MFA setup.')),
    });
  };

  const handleVerify = (event: FormEvent) => {
    event.preventDefault();
    verify.mutate(
      { code: code.trim() },
      {
        onSuccess: (result) => {
          setShownCodes(result.recovery_codes);
          setEnrollment(null);
          setCode('');
          toast.success('MFA enabled');
        },
        onError: (error) => toast.error(errorMessage(error, 'That code was not accepted.')),
      },
    );
  };

  const handleDisable = (event: FormEvent) => {
    event.preventDefault();
    disable.mutate(
      { password, code: disableCode.trim() },
      {
        onSuccess: () => {
          setPassword('');
          setDisableCode('');
          toast.success('MFA disabled');
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not disable MFA.')),
      },
    );
  };

  const handleRegenerate = (event: FormEvent) => {
    event.preventDefault();
    regenerate.mutate(
      { password, code: regenCode.trim() || undefined },
      {
        onSuccess: (result) => {
          setShownCodes(result.recovery_codes);
          setPassword('');
          setRegenCode('');
          toast.success('Recovery codes regenerated');
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not regenerate codes.')),
      },
    );
  };

  const handleRevoke = () => {
    if (pendingRevoke === null) return;
    const done = () => setPendingRevoke(null);
    if (pendingRevoke.kind === 'one') {
      const id = pendingRevoke.id;
      const isCurrent = sessionItems.some((session) => session.id === id && session.is_current);
      revoke.mutate(
        { sessionId: id, isCurrent },
        {
          onSuccess: () => {
            done();
            if (isCurrent) navigate('/login', { replace: true });
          },
        },
      );
    } else if (pendingRevoke.kind === 'others') {
      revokeOthers.mutate(undefined, { onSuccess: done });
    } else {
      revokeAll.mutate(undefined, {
        onSuccess: () => {
          done();
          navigate('/login', { replace: true });
        },
      });
    }
  };

  const revokePending = revoke.isPending || revokeOthers.isPending || revokeAll.isPending;

  return (
    <PageLayout
      title="Security"
      subtitle="Multi-factor authentication and the devices signed in to your account"
    >
      <div className="space-y-6">
        {status?.setup_required ? (
          <Alert variant="warning" role="alert">
            Your administrator requires multi-factor authentication. Enroll below to keep using
            Dispatch.
          </Alert>
        ) : null}

        <section
          aria-labelledby="mfa-heading"
          className="space-y-4 rounded-lg border border-border bg-bg-surface p-4"
        >
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="mfa-heading" className="text-section-title text-fg">
              Multi-factor authentication
            </h2>
            {status?.enabled ? (
              <Badge variant="success">Enabled</Badge>
            ) : (
              <Badge variant="neutral">Not enabled</Badge>
            )}
            {status?.required ? <Badge variant="warning">Required by policy</Badge> : null}
          </div>

          {mfa.isLoading ? (
            <Skeleton lines={2} />
          ) : mfa.isError ? (
            <ErrorState
              error={mfa.error}
              title="Unable to load MFA status"
              onRetry={() => void mfa.refetch()}
            />
          ) : shownCodes !== null ? (
            <div className="space-y-3">
              <RecoveryCodes codes={shownCodes} />
              <Button type="button" variant="secondary" onClick={() => setShownCodes(null)}>
                I have saved my codes
              </Button>
            </div>
          ) : enrollment !== null ? (
            <form onSubmit={handleVerify} className="space-y-3" noValidate>
              <p className="text-small text-fg-muted">
                Add this account to your authenticator app by scanning the URI as a QR code or
                entering the secret manually, then confirm the 6-digit code.
              </p>
              <div className="space-y-2 rounded border border-border p-3 text-small">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-fg">Secret</span>
                  <code className="break-all rounded bg-bg-muted px-2 py-1">
                    {enrollment.secret}
                  </code>
                  <CopyButton value={enrollment.secret} showLabel />
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-fg">Provisioning URI</span>
                  <CopyButton value={enrollment.provisioning_uri} showLabel />
                </div>
                <p className="break-all text-fg-muted">{enrollment.provisioning_uri}</p>
              </div>
              <FormField
                id="mfa-enroll-code"
                label="Authentication code"
                autoComplete="one-time-code"
                value={code}
                onChange={setCode}
                required
              />
              <div className="flex flex-wrap gap-2">
                <Button
                  type="submit"
                  className="touch-target"
                  disabled={code.trim() === ''}
                  loading={verify.isPending}
                >
                  Enable MFA
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  className="touch-target"
                  onClick={() => {
                    setEnrollment(null);
                    setCode('');
                  }}
                >
                  Cancel
                </Button>
              </div>
            </form>
          ) : status?.enabled ? (
            <div className="space-y-4">
              <p className="text-small text-fg-muted">
                Recovery codes remaining: {status.recovery_codes_remaining}
              </p>
              <form
                onSubmit={handleRegenerate}
                className="flex flex-wrap items-end gap-3"
                noValidate
              >
                {hasPassword ? (
                  <FormField
                    id="mfa-regen-password"
                    label="Password"
                    type="password"
                    autoComplete="current-password"
                    value={password}
                    onChange={setPassword}
                    required
                  />
                ) : (
                  <FormField
                    id="mfa-regen-code"
                    label="Authentication code"
                    autoComplete="one-time-code"
                    value={regenCode}
                    onChange={setRegenCode}
                    required
                  />
                )}
                <Button
                  type="submit"
                  variant="secondary"
                  className="touch-target"
                  disabled={hasPassword ? password === '' : regenCode.trim() === ''}
                  loading={regenerate.isPending}
                >
                  Regenerate recovery codes
                </Button>
              </form>
              <form
                onSubmit={handleDisable}
                className="flex flex-wrap items-end gap-3 border-t border-border pt-4"
                noValidate
              >
                {hasPassword ? (
                  <FormField
                    id="mfa-disable-password"
                    label="Password to disable MFA"
                    type="password"
                    autoComplete="current-password"
                    value={password}
                    onChange={setPassword}
                    required
                  />
                ) : null}
                <FormField
                  id="mfa-disable-code"
                  label="Current code"
                  autoComplete="one-time-code"
                  value={disableCode}
                  onChange={setDisableCode}
                  required
                />
                <Button
                  type="submit"
                  variant="danger-outline"
                  className="touch-target"
                  disabled={
                    disableCode.trim() === '' || (hasPassword && password === '')
                  }
                  loading={disable.isPending}
                >
                  Disable MFA
                </Button>
              </form>
            </div>
          ) : (
            <div className="space-y-3">
              <p className="text-small text-fg-muted">
                Protect your account with a time-based one-time code from any authenticator app.
              </p>
              <Button
                type="button"
                className="touch-target"
                onClick={handleEnroll}
                loading={enroll.isPending}
              >
                Set up MFA
              </Button>
            </div>
          )}
        </section>

        <section
          aria-labelledby="sessions-heading"
          className="space-y-4 rounded-lg border border-border bg-bg-surface p-4"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="sessions-heading" className="text-section-title text-fg">
              Sessions
            </h2>
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                className="touch-target"
                onClick={() => setPendingRevoke({ kind: 'others' })}
              >
                Revoke other sessions
              </Button>
              <Button
                type="button"
                variant="danger-outline"
                size="sm"
                className="touch-target"
                onClick={() => setPendingRevoke({ kind: 'all' })}
              >
                Revoke all sessions
              </Button>
            </div>
          </div>
          {sessions.isLoading ? (
            <Skeleton lines={3} />
          ) : sessions.isError ? (
            <ErrorState
              error={sessions.error}
              title="Unable to load sessions"
              onRetry={() => void sessions.refetch()}
            />
          ) : sessionItems.length === 0 ? (
            <EmptyState
              title="No active sessions"
              description="Signing in again will create one."
            />
          ) : (
            <ul className="divide-y divide-border">
              {sessionItems.map((session) => (
                <li key={session.id} className="flex flex-wrap items-center gap-3 py-3">
                  <span className="text-small text-fg-muted">#{session.id}</span>
                  {session.is_current ? <Badge variant="info">This device</Badge> : null}
                  {session.mfa_verified ? <Badge variant="success">MFA verified</Badge> : null}
                  <span className="text-small text-fg-muted">
                    Started {formatDateTime(session.created_at)}
                  </span>
                  <span className="text-small text-fg-muted">
                    Last seen {formatDateTime(session.last_seen_at)}
                  </span>
                  <span className="text-small text-fg-muted">
                    Expires {formatDateTime(session.expires_at)}
                  </span>
                  {session.ip_address ? (
                    <span className="text-small text-fg-faint">{session.ip_address}</span>
                  ) : null}
                  <span className="ms-auto">
                    <Button
                      type="button"
                      size="sm"
                      variant="danger-outline"
                      className="touch-target"
                      aria-label={`Revoke session ${session.id}`}
                      onClick={() => setPendingRevoke({ kind: 'one', id: session.id })}
                    >
                      Revoke
                    </Button>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      <ConfirmDialog
        open={pendingRevoke !== null}
        title={
          pendingRevoke?.kind === 'all'
            ? 'Revoke every session?'
            : pendingRevoke?.kind === 'others'
              ? 'Revoke other sessions?'
              : 'Revoke this session?'
        }
        description={
          pendingRevoke?.kind === 'all'
            ? 'Every device, including this one, will be signed out immediately.'
            : 'The selected device(s) will have to sign in again.'
        }
        confirmLabel="Revoke"
        loading={revokePending}
        onConfirm={handleRevoke}
        onCancel={() => setPendingRevoke(null)}
        onOpenChange={(next) => {
          if (!next) setPendingRevoke(null);
        }}
      />
    </PageLayout>
  );
}

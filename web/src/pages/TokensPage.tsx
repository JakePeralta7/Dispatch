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
  SelectField,
  Skeleton,
} from '@ui';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import {
  type ApiTokenRead,
  useApiTokens,
  useCreateApiToken,
  useRevokeApiToken,
} from '../api/hooks';

function formatWhen(iso: string | null): string {
  if (iso === null) return 'Never';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

function formatDay(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleDateString();
}

function dayCount(days: number): string {
  return `${days} day${days === 1 ? '' : 's'}`;
}

/**
 * D9 reminder-only label: names why a token is due for rotation, or null
 * when it is not. Revoked tokens already carry their own badge and are
 * never rotated. A due token still authenticates; this never blocks.
 */
function tokenRotationLabel(token: ApiTokenRead): string | null {
  if (token.revoked_at !== null || !token.rotation_due) return null;
  const reasons = token.rotation_reasons ?? [];
  const parts: string[] = [];
  if (reasons.includes('age_exceeded')) {
    parts.push(`${dayCount(token.age_days)} old`);
  }
  if (reasons.includes('expiring_soon')) {
    parts.push(`expires in ${dayCount(token.days_until_expiry ?? 0)}`);
  }
  if (reasons.includes('expired')) {
    parts.push('expired');
  }
  return parts.length > 0 ? `Rotation due — ${parts.join(', ')}` : 'Rotation due';
}

function RotationBadge({ token }: { token: ApiTokenRead }) {
  const label = tokenRotationLabel(token);
  if (label === null) return null;
  return <Badge variant="warning">{label}</Badge>;
}

/**
 * API token settings (Task 12): create (name + scope; the plaintext is
 * shown exactly once with a copy affordance and discarded on dismiss),
 * list with last-used, and revoke behind a confirmation.
 */
export function TokensPage() {
  const tokens = useApiTokens();
  const createToken = useCreateApiToken();
  const revokeToken = useRevokeApiToken();
  const [name, setName] = useState('');
  const [scope, setScope] = useState('read');
  const [plaintext, setPlaintext] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<ApiTokenRead | null>(null);

  const handleCreate = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (trimmed === '') return;
    createToken.mutate(
      { name: trimmed, scopes: scope === 'write' ? ['read', 'write'] : ['read'] },
      {
        onSuccess: (created) => {
          setPlaintext(created.token);
          setName('');
          toast.success(`Token “${created.name}” created`);
        },
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not create the token.'),
      },
    );
  };

  const handleRevoke = () => {
    if (revoking === null) return;
    revokeToken.mutate(revoking.id, {
      onSuccess: () => {
        toast.success(`Token “${revoking.name}” revoked`);
        setRevoking(null);
      },
      onError: (error) =>
        toast.error(error instanceof Error ? error.message : 'Could not revoke the token.'),
    });
  };

  const tokenItems = tokens.data?.items ?? [];

  return (
    <PageLayout
      title="API tokens"
      subtitle="Programmatic access with your permissions; scopes only narrow what a token can do"
    >
      <div className="space-y-6">
        <form
          onSubmit={handleCreate}
          className="flex flex-wrap items-end gap-3 rounded-lg border border-border bg-bg-surface p-4"
          noValidate
        >
          <FormField
            id="token-name"
            label="Name"
            autoComplete="off"
            placeholder="e.g. CI pipeline"
            value={name}
            onChange={setName}
            required
          />
          <SelectField
            id="token-scope"
            label="Scope"
            value={scope}
            onChange={setScope}
            options={[
              { value: 'read', label: 'Read only' },
              { value: 'write', label: 'Read and write' },
            ]}
          />
          <Button
            type="submit"
            className="touch-target"
            disabled={name.trim() === ''}
            loading={createToken.isPending}
          >
            Create token
          </Button>
        </form>

        {plaintext !== null ? (
          <Alert variant="warning" role="status">
            <span className="flex flex-wrap items-center gap-3">
              <span>Copy this token now — it is shown only once and cannot be recovered.</span>
              <code className="break-all rounded bg-bg-muted px-2 py-1 text-small">
                {plaintext}
              </code>
              <CopyButton value={plaintext} showLabel />
              <Button
                type="button"
                size="sm"
                variant="secondary"
                className="touch-target"
                onClick={() => setPlaintext(null)}
              >
                I&rsquo;ve saved it
              </Button>
            </span>
          </Alert>
        ) : null}

        {tokens.isLoading ? (
          <Skeleton lines={3} />
        ) : tokens.isError ? (
          <ErrorState
            error={tokens.error}
            title="Unable to load tokens"
            onRetry={() => void tokens.refetch()}
          />
        ) : tokenItems.length === 0 ? (
          <EmptyState
            title="No API tokens yet"
            description="Create a token to call the Dispatch API from scripts and CI with an Authorization: Bearer header."
          />
        ) : (
          <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
            {tokenItems.map((token) => (
              <li key={token.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
                <span className="font-medium text-fg">{token.name}</span>
                {token.scopes.map((scopeName) => (
                  <Badge key={scopeName} variant={scopeName === 'write' ? 'info' : 'neutral'}>
                    {scopeName}
                  </Badge>
                ))}
                <RotationBadge token={token} />
                <span className="text-small text-fg-muted">
                  Created {formatDay(token.created_at)}
                </span>
                <span className="text-small text-fg-muted">
                  Last used {formatWhen(token.last_used_at)}
                </span>
                {token.revoked_at !== null ? <Badge variant="danger">Revoked</Badge> : null}
                <span className="ms-auto">
                  {token.revoked_at === null ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="danger-outline"
                      className="touch-target"
                      aria-label={`Revoke ${token.name}`}
                      onClick={() => setRevoking(token)}
                    >
                      Revoke
                    </Button>
                  ) : null}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <ConfirmDialog
        open={revoking !== null}
        title={revoking ? `Revoke “${revoking.name}”?` : 'Revoke token'}
        description="Anything using this token will stop working immediately. This cannot be undone."
        confirmLabel="Revoke token"
        loading={revokeToken.isPending}
        onConfirm={handleRevoke}
        onCancel={() => setRevoking(null)}
        onOpenChange={(next) => {
          if (!next) setRevoking(null);
        }}
      />
    </PageLayout>
  );
}

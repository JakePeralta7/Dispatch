import {
  Alert,
  Badge,
  Button,
  Card,
  ConfirmDialog,
  Dialog,
  Field,
  FormField,
  Input,
  SelectField,
} from '@ui';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type ProjectRead,
  type ShareLinkCreated,
  type ShareLinkCreatePayload,
  type ShareLinkRead,
  useCreateShareLink,
  useProjectBoards,
  useRevokeShareLink,
  useShareLinks,
} from '../../api/hooks';

type ShareScope = ShareLinkCreatePayload['scope'];

function scopeLabel(link: ShareLinkRead): string {
  if (link.scope === 'board') return `Board #${link.board_id ?? '?'}`;
  if (link.scope === 'task') return `Task #${link.task_id ?? '?'}`;
  return 'Whole project';
}

function formatTimestamp(value: string | null | undefined): string {
  if (!value) return 'Never';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

interface CreateShareDialogProps {
  projectId: number;
  onCreated: (created: ShareLinkCreated) => void;
  onClose: () => void;
}

function CreateShareDialog({ projectId, onCreated, onClose }: CreateShareDialogProps) {
  const boards = useProjectBoards(projectId);
  const create = useCreateShareLink(projectId);
  const [scope, setScope] = useState<ShareScope>('project');
  const [boardId, setBoardId] = useState('');
  const [taskId, setTaskId] = useState('');
  const [label, setLabel] = useState('');
  const [expiresAt, setExpiresAt] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);

  const boardOptions = boards.data?.items ?? [];
  const targetMissing =
    (scope === 'board' && boardId === '') || (scope === 'task' && taskId.trim() === '');

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (create.isPending || targetMissing) return;
    setError(null);
    const payload: ShareLinkCreatePayload = { scope };
    if (scope === 'board') payload.board_id = Number(boardId);
    if (scope === 'task') payload.task_id = Number(taskId);
    if (label.trim() !== '') payload.label = label.trim();
    if (expiresAt !== '') payload.expires_at = new Date(expiresAt).toISOString();
    if (password !== '') payload.password = password;
    try {
      const created = await create.mutateAsync(payload);
      onCreated(created);
      toast.success('Share link created');
      onClose();
    } catch (cause) {
      setError(errorMessage(cause, 'Could not create the share link.'));
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !create.isPending) onClose();
      }}
      title="New share link"
      description="A read-only link to this project, one board or one task. Anyone with the link can view it."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error !== null ? (
          <Alert variant="error" role="alert">
            {error}
          </Alert>
        ) : null}
        <SelectField
          id="share-scope"
          label="Scope"
          value={scope}
          onChange={(value) => setScope(value as ShareScope)}
          options={[
            { value: 'project', label: 'Whole project' },
            { value: 'board', label: 'One board' },
            { value: 'task', label: 'One task' },
          ]}
        />
        {scope === 'board' ? (
          <SelectField
            id="share-board"
            label="Board"
            value={boardId}
            onChange={setBoardId}
            options={[
              { value: '', label: 'Choose a board' },
              ...boardOptions.map((board) => ({ value: String(board.id), label: board.name })),
            ]}
          />
        ) : null}
        {scope === 'task' ? (
          <FormField
            id="share-task"
            label="Task ID"
            type="number"
            min={1}
            value={taskId}
            onChange={setTaskId}
            hint="The numeric id of a task in this project."
            required
          />
        ) : null}
        <FormField
          id="share-label"
          label="Label"
          value={label}
          onChange={setLabel}
          hint="Optional note for your team (never shown publicly)."
        />
        <Field
          id="share-expiry"
          label="Expires at"
          hint="Optional; after this the link stops working."
        >
          <Input
            id="share-expiry"
            type="datetime-local"
            value={expiresAt}
            onChange={(event) => setExpiresAt(event.target.value)}
          />
        </Field>
        <Field
          id="share-password"
          label="Password"
          hint="Optional (8-128 characters). Visitors must enter it before viewing."
        >
          <Input
            id="share-password"
            type="password"
            autoComplete="new-password"
            minLength={8}
            maxLength={128}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </Field>
        <div className="flex justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            onClick={onClose}
            disabled={create.isPending}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            className="touch-target"
            loading={create.isPending}
            disabled={targetMissing}
          >
            Create link
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** Share-link administration for one project (admin+ creates/revokes). */
export function ShareLinksSection({ project }: { project: ProjectRead }) {
  const canManage = project.role === 'admin' || project.role === 'owner';
  // The list is admin+ server-side: do not fire a doomed request for viewers.
  const links = useShareLinks(project.id, canManage);
  const revoke = useRevokeShareLink(project.id);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<ShareLinkCreated | null>(null);
  const [revoking, setRevoking] = useState<ShareLinkRead | null>(null);
  const [revokeError, setRevokeError] = useState<string | null>(null);
  const items = links.data?.items ?? [];

  const copyLink = async (token: string) => {
    const url = `${window.location.origin}/share/${token}`;
    try {
      await navigator.clipboard.writeText(url);
      toast.success('Link copied');
    } catch {
      toast.error('Could not copy; select the link and copy it manually.');
    }
  };

  const handleRevoke = () => {
    if (revoking === null) return;
    setRevokeError(null);
    revoke.mutate(revoking.id, {
      onSuccess: () => {
        toast.success('Share link revoked');
        setRevoking(null);
      },
      onError: (cause) => setRevokeError(errorMessage(cause, 'Could not revoke the link.')),
    });
  };

  return (
    <Card className="space-y-4 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="share-links-heading" className="text-lg font-semibold text-fg">
            Public share links
          </h2>
          <p className="text-sm text-fg-muted">
            Read-only links for clients and stakeholders: the whole project, one board or one task,
            with optional expiry and password.
          </p>
        </div>
        {canManage ? (
          <Button type="button" className="touch-target" onClick={() => setCreating(true)}>
            New share link
          </Button>
        ) : null}
      </div>
      {!canManage ? (
        <Alert variant="info" role="status">
          Only project admins and owners can create or revoke share links.
        </Alert>
      ) : null}
      {created !== null ? (
        <Alert variant="success" role="status">
          <p className="font-medium">Link created - copy it now, it is shown once.</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Input
              aria-label="New share link"
              readOnly
              value={`${window.location.origin}/share/${created.token}`}
              className="min-w-0 flex-1 font-mono text-xs"
            />
            <Button type="button" size="sm" onClick={() => void copyLink(created.token)}>
              Copy
            </Button>
            <Button type="button" size="sm" variant="secondary" onClick={() => setCreated(null)}>
              Dismiss
            </Button>
          </div>
        </Alert>
      ) : null}
      {links.isLoading ? (
        <p className="text-sm text-fg-muted">Loading share links…</p>
      ) : links.isError ? (
        <Alert variant="error" role="alert">
          {errorMessage(links.error, 'Could not load share links.')}
        </Alert>
      ) : items.length === 0 ? (
        <p className="text-sm text-fg-muted">No share links yet.</p>
      ) : (
        <ul aria-label="Share links" className="space-y-2">
          {items.map((link) => (
            <li key={link.id} className="rounded-lg border border-border p-3">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="neutral">{link.scope}</Badge>
                <span className="text-sm font-medium text-fg">{scopeLabel(link)}</span>
                <span className="font-mono text-xs text-fg-muted">{link.token_prefix}…</span>
                {link.has_password ? <Badge variant="info">Password</Badge> : null}
                {link.revoked_at !== null ? (
                  <Badge variant="danger">Revoked</Badge>
                ) : link.is_expired ? (
                  <Badge variant="warning">Expired</Badge>
                ) : null}
                {link.label ? <span className="text-sm text-fg-muted">{link.label}</span> : null}
                {canManage && link.revoked_at === null ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="danger-outline"
                    className="ml-auto touch-target"
                    onClick={() => {
                      setRevokeError(null);
                      setRevoking(link);
                    }}
                  >
                    Revoke
                  </Button>
                ) : null}
              </div>
              <p className="mt-1 text-xs text-fg-muted">
                Expires: {formatTimestamp(link.expires_at)} · Last used:{' '}
                {formatTimestamp(link.last_used_at)} · Views: {link.access_count}
              </p>
            </li>
          ))}
        </ul>
      )}
      {creating ? (
        <CreateShareDialog
          projectId={project.id}
          onCreated={setCreated}
          onClose={() => setCreating(false)}
        />
      ) : null}
      {revoking !== null ? (
        <ConfirmDialog
          open
          title="Revoke this share link?"
          description="The link stops working immediately for everyone. This cannot be undone."
          confirmLabel="Revoke link"
          variant="danger"
          loading={revoke.isPending}
          error={
            revokeError !== null ? (
              <Alert variant="error" role="alert">
                {revokeError}
              </Alert>
            ) : undefined
          }
          onConfirm={handleRevoke}
          onCancel={() => setRevoking(null)}
        />
      ) : null}
    </Card>
  );
}

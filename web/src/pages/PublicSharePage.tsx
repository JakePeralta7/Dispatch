import { Alert, Badge, Button, Field, FirstRunShell, Input, Skeleton } from '@ui';
import { type FormEvent, useState } from 'react';
import { useParams } from 'react-router-dom';
import { errorMessage } from '../api/errors';
import { isPasswordRequired, usePublicShare, useUnlockPublicShare } from '../api/hooks';
import type { PublicShareRead, PublicTaskSummary } from '../api/types';

function formatDate(value: string | null | undefined): string | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString();
}

function StatusBadge({ task }: { task: PublicTaskSummary }) {
  return (
    <Badge
      variant={
        task.status_category === 'done'
          ? 'success'
          : task.status_category === 'in_progress'
            ? 'info'
            : 'neutral'
      }
    >
      {task.status}
    </Badge>
  );
}

function TaskList({ tasks }: { tasks: readonly PublicTaskSummary[] }) {
  if (tasks.length === 0) {
    return <p className="text-sm text-fg-muted">No tasks to show.</p>;
  }
  return (
    <ul aria-label="Tasks" className="space-y-2">
      {tasks.map((task) => (
        <li key={task.key} className="rounded-lg border border-border p-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs text-fg-muted">{task.key}</span>
            <span className="font-medium text-fg">{task.title}</span>
            <StatusBadge task={task} />
            {task.priority !== 'none' ? <Badge variant="neutral">{task.priority}</Badge> : null}
          </div>
          {task.due_date || task.assignee ? (
            <p className="mt-1 text-sm text-fg-muted">
              {task.assignee ? <span>{task.assignee}</span> : null}
              {task.assignee && task.due_date ? <span aria-hidden="true"> · </span> : null}
              {task.due_date ? <span>Due {formatDate(task.due_date)}</span> : null}
            </p>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

function ShareBody({ share }: { share: PublicShareRead }) {
  const created = formatDate(share.task?.created_at);
  const updated = formatDate(share.task?.updated_at);
  return (
    <div className="space-y-6">
      <header className="space-y-1">
        <p className="text-sm text-fg-muted">Shared read-only view</p>
        <p className="text-2xl font-semibold text-fg">{share.project.name}</p>
        <p className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
          <Badge variant="neutral" className="font-mono">
            {share.project.key}
          </Badge>
          <span>Project</span>
          {share.board ? (
            <>
              <span aria-hidden="true">/</span>
              <span>{share.board.name}</span>
            </>
          ) : null}
        </p>
      </header>

      {share.project.description ? (
        <p className="text-sm text-fg-muted">{share.project.description}</p>
      ) : null}

      {share.truncated ? (
        <Alert variant="info" role="status">
          Only the first tasks are shown. Open a task-specific link for full detail.
        </Alert>
      ) : null}

      {share.scope === 'task' && share.task ? (
        <section aria-labelledby="shared-task" className="space-y-3">
          <div className="rounded-lg border border-border p-4">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-xs text-fg-muted">{share.task.key}</span>
              <h2 id="shared-task" className="text-lg font-semibold text-fg">
                {share.task.title}
              </h2>
              <Badge
                variant={
                  share.task.status_category === 'done'
                    ? 'success'
                    : share.task.status_category === 'in_progress'
                      ? 'info'
                      : 'neutral'
                }
              >
                {share.task.status}
              </Badge>
            </div>
            <dl className="mt-3 grid grid-cols-1 gap-2 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-fg-muted">Priority</dt>
                <dd className="text-fg">{share.task.priority}</dd>
              </div>
              {share.task.assignee ? (
                <div>
                  <dt className="text-fg-muted">Assignee</dt>
                  <dd className="text-fg">{share.task.assignee}</dd>
                </div>
              ) : null}
              {share.task.due_date ? (
                <div>
                  <dt className="text-fg-muted">Due</dt>
                  <dd className="text-fg">{formatDate(share.task.due_date)}</dd>
                </div>
              ) : null}
              {created ? (
                <div>
                  <dt className="text-fg-muted">Created</dt>
                  <dd className="text-fg">{created}</dd>
                </div>
              ) : null}
              {updated ? (
                <div>
                  <dt className="text-fg-muted">Updated</dt>
                  <dd className="text-fg">{updated}</dd>
                </div>
              ) : null}
            </dl>
            {share.task.description_text ? (
              <p className="mt-3 whitespace-pre-wrap text-sm text-fg">
                {share.task.description_text}
              </p>
            ) : null}
          </div>
          {share.task.subtasks.length > 0 ? (
            <section aria-labelledby="shared-subtasks" className="space-y-2">
              <h3 id="shared-subtasks" className="text-sm font-semibold text-fg">
                Subtasks
              </h3>
              <TaskList tasks={share.task.subtasks} />
            </section>
          ) : null}
        </section>
      ) : (
        <section aria-labelledby="shared-tasks" className="space-y-3">
          <h2 id="shared-tasks" className="text-lg font-semibold text-fg">
            Tasks
          </h2>
          <TaskList tasks={share.tasks} />
        </section>
      )}

      {share.statuses.length > 0 ? (
        <section aria-labelledby="shared-columns" className="space-y-2">
          <h2 id="shared-columns" className="text-sm font-semibold text-fg">
            Columns
          </h2>
          <p className="flex flex-wrap gap-2">
            {share.statuses.map((status) => (
              <Badge key={status.name} variant="neutral">
                {status.name}
              </Badge>
            ))}
          </p>
        </section>
      ) : null}
    </div>
  );
}

/**
 * Portal-lite public page (E19): the capability token in the URL is the only
 * authorization. It renders only the sanitized public payload (no comments,
 * attachments, emails or other projects), prompts for a password when the
 * link is protected, and shows the same unavailable state for unknown,
 * revoked, expired and archived links. It never calls authenticated APIs.
 */
export function PublicSharePage() {
  const { token } = useParams();
  const [unlockToken, setUnlockToken] = useState<string | null>(null);
  const [password, setPassword] = useState('');
  const share = usePublicShare(token, unlockToken);
  const unlock = useUnlockPublicShare(token ?? '');
  const passwordRequired = isPasswordRequired(share.error);

  const handleUnlock = (event: FormEvent) => {
    event.preventDefault();
    if (!password || unlock.isPending) return;
    unlock.mutate(password, {
      onSuccess: (result) => {
        setUnlockToken(result.unlock_token);
        setPassword('');
      },
    });
  };

  if (share.isLoading) {
    return (
      <FirstRunShell appName="Dispatch" title="Loading shared view">
        <Skeleton lines={4} />
      </FirstRunShell>
    );
  }

  if (passwordRequired) {
    return (
      <FirstRunShell appName="Dispatch" title="Password required">
        <form onSubmit={handleUnlock} className="space-y-4" noValidate>
          <p className="text-sm text-fg-muted">
            This link is protected. Enter the password you were given to view it.
          </p>
          <Field id="share-password" label="Password">
            <Input
              id="share-password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
          </Field>
          {unlock.isError ? (
            <Alert variant="error" role="alert">
              {errorMessage(unlock.error, 'The password is incorrect.')}
            </Alert>
          ) : null}
          <Button
            type="submit"
            className="touch-target w-full"
            loading={unlock.isPending}
            disabled={unlock.isPending || password.length === 0}
          >
            Unlock
          </Button>
        </form>
      </FirstRunShell>
    );
  }

  if (share.isError || !share.data) {
    return (
      <FirstRunShell appName="Dispatch" title="Link unavailable">
        <Alert variant="warning" role="alert">
          <p className="font-medium">This shared view is unavailable.</p>
          <p className="mt-1 text-sm">
            The link may have been revoked or expired, or the project may no longer be shared. Ask
            the person who sent it for a current link.
          </p>
        </Alert>
      </FirstRunShell>
    );
  }

  return (
    <FirstRunShell appName="Dispatch" title={share.data.project.name}>
      <ShareBody share={share.data} />
    </FirstRunShell>
  );
}

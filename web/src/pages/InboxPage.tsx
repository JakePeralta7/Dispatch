import { Button, EmptyState, ErrorState, PageLayout, Skeleton } from '@ui';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { type InboxEntryRead, useInbox, useMarkAllInboxRead, useMarkInboxRead } from '../api/hooks';

function humanizeVerb(verb: string): string {
  const words = verb.replaceAll('.', ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function formatWhen(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

/**
 * Derived inbox (Task 12): activity where the actor is not you and you
 * are the task's assignee, creator, or watcher, computed live server-
 * side. Clicking an entry marks it read and opens the task; Mark all
 * read covers everything currently matching.
 */
export function InboxPage() {
  const navigate = useNavigate();
  const inbox = useInbox();
  const markRead = useMarkInboxRead();
  const markAll = useMarkAllInboxRead();
  const entries: InboxEntryRead[] = (inbox.data?.pages ?? []).flatMap((page) => page.items);
  const unreadCount = entries.filter((entry) => !entry.is_read).length;

  const openEntry = (entry: InboxEntryRead) => {
    if (!entry.is_read) {
      markRead.mutate([entry.id], {
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not mark as read.'),
      });
    }
    navigate(`/projects/${entry.project_id}?task=${entry.task_id}`);
  };

  return (
    <PageLayout
      title="Inbox"
      subtitle="Activity on tasks assigned to you, created by you, or watched by you"
      actions={
        <Button
          type="button"
          variant="secondary"
          className="touch-target"
          disabled={unreadCount === 0 || markAll.isPending}
          loading={markAll.isPending}
          onClick={() =>
            markAll.mutate(undefined, {
              onSuccess: () => toast.success('All caught up'),
              onError: (error) =>
                toast.error(error instanceof Error ? error.message : 'Could not mark all read.'),
            })
          }
        >
          Mark all read
        </Button>
      }
    >
      {inbox.isLoading ? (
        <Skeleton lines={3} />
      ) : inbox.isError ? (
        <ErrorState
          error={inbox.error}
          title="Unable to load your inbox"
          onRetry={() => void inbox.refetch()}
        />
      ) : entries.length === 0 ? (
        <EmptyState
          title="Inbox zero"
          description="Nothing new: activity on tasks assigned to you, created by you, or watched by you will appear here."
        />
      ) : (
        <div className="space-y-3">
          <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
            {entries.map((entry) => (
              <li key={entry.id}>
                <button
                  type="button"
                  onClick={() => openEntry(entry)}
                  className={`flex w-full flex-wrap items-center gap-3 px-4 py-3 text-start touch-target hover:bg-bg-muted focus-ring ${
                    entry.is_read ? '' : 'bg-accent-50 font-semibold'
                  }`}
                >
                  {!entry.is_read ? (
                    <span
                      className="h-2 w-2 shrink-0 rounded-full bg-accent-500"
                      role="img"
                      aria-label="Unread"
                    />
                  ) : null}
                  <span className="text-caption font-medium text-fg-muted">{entry.task_key}</span>
                  <span className="text-fg">{entry.task_title}</span>
                  <span className="text-small text-fg-muted">
                    {humanizeVerb(entry.verb)}
                    {entry.actor ? ` by ${entry.actor.display_name}` : ''}
                  </span>
                  <span className="text-small text-fg-muted">
                    {entry.project_name} ({entry.project_key})
                  </span>
                  <span className="ms-auto text-caption text-fg-muted">
                    {formatWhen(entry.created_at)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {inbox.hasNextPage ? (
            <Button
              type="button"
              variant="secondary"
              className="touch-target"
              disabled={inbox.isFetchingNextPage}
              loading={inbox.isFetchingNextPage}
              onClick={() => void inbox.fetchNextPage()}
            >
              Load older
            </Button>
          ) : null}
        </div>
      )}
    </PageLayout>
  );
}

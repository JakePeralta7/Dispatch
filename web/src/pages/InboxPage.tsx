import { Button, EmptyState, ErrorState, PageLayout, Select, Skeleton } from '@ui';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  type InboxEntryRead,
  useInbox,
  useMarkAllInboxRead,
  useMarkInboxRead,
  useMyProjects,
} from '../api/hooks';
import { formatDateTime } from '../features/shared/dates';

function humanizeVerb(verb: string): string {
  const words = verb.replaceAll('.', ' ').replaceAll('_', ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const TYPE_OPTIONS = [
  { value: '', label: 'Everything' },
  { value: 'mention', label: 'Mentions' },
  { value: 'comment', label: 'Comments' },
  { value: 'assignment', label: 'Assignments' },
  { value: 'reminder', label: 'Reminders' },
  { value: 'approval', label: 'Approvals' },
  { value: 'task', label: 'Task changes' },
  { value: 'project', label: 'Project updates' },
] as const;

/**
 * Derived inbox (Task 12, filtered in E06): activity where the actor is
 * not you and you are the task's assignee, creator, or watcher, computed
 * live server-side. Filters live in the URL (`unread`, `type`, `project`)
 * so a narrowed inbox is bookmarkable. Clicking an entry marks it read
 * and opens the task; Mark all read covers everything currently matching.
 */
export function InboxPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const unreadOnly = searchParams.get('unread') === '1';
  const type = searchParams.get('type') ?? '';
  const projectParam = Number(searchParams.get('project') ?? '');
  const projectId = Number.isInteger(projectParam) && projectParam > 0 ? projectParam : null;
  const projects = useMyProjects();
  const inbox = useInbox({ unreadOnly, type: type || null, projectId });
  const markRead = useMarkInboxRead();
  const markAll = useMarkAllInboxRead();
  const entries: InboxEntryRead[] = (inbox.data?.pages ?? []).flatMap((page) => page.items);
  const unreadCount = entries.filter((entry) => !entry.is_read).length;

  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value === '') next.delete(key);
    else next.set(key, value);
    setSearchParams(next, { replace: true });
  };

  const openEntry = (entry: InboxEntryRead) => {
    if (!entry.is_read) {
      markRead.mutate([entry.id], {
        onError: (error) => toast.error(errorMessage(error, 'Could not mark as read.')),
      });
    }
    navigate(entry.url_path ?? `/projects/${entry.project_id}?task=${entry.task_id}`);
  };

  return (
    <PageLayout
      title="Inbox"
      subtitle="Activity on tasks assigned to you, created by you, or watched by you, plus project status updates"
      actions={
        <Button
          type="button"
          variant="secondary"
          className="touch-target"
          disabled={unreadCount === 0 || markAll.isPending}
          loading={markAll.isPending}
          onClick={() =>
            markAll.mutate(
              { type: type || null, projectId },
              {
                onSuccess: () => toast.success('All caught up'),
                onError: (error) => toast.error(errorMessage(error, 'Could not mark all read.')),
              },
            )
          }
        >
          Mark all read
        </Button>
      }
    >
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <label htmlFor="inbox-filter-type" className="flex flex-col gap-1 text-sm text-fg-muted">
          <span>Type</span>
          <Select
            id="inbox-filter-type"
            value={type}
            onChange={(event) => setFilter('type', event.target.value)}
          >
            {TYPE_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </Select>
        </label>
        <label htmlFor="inbox-filter-project" className="flex flex-col gap-1 text-sm text-fg-muted">
          <span>Project</span>
          <Select
            id="inbox-filter-project"
            value={projectId === null ? '' : String(projectId)}
            onChange={(event) => setFilter('project', event.target.value)}
          >
            <option value="">All projects</option>
            {(projects.data?.items ?? []).map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </Select>
        </label>
        <label className="flex items-center gap-2 pb-2 text-sm text-fg-muted">
          <input
            type="checkbox"
            checked={unreadOnly}
            onChange={(event) => setFilter('unread', event.target.checked ? '1' : '')}
          />
          Unread only
        </label>
      </div>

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
          description="Nothing matches: activity on tasks assigned to you, created by you, or watched by you will appear here."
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
                  <span className="text-caption font-medium text-fg-muted">
                    {entry.task_key ?? 'Project'}
                  </span>
                  <span className="text-fg">
                    {entry.task_title ?? entry.notification_title ?? humanizeVerb(entry.verb)}
                  </span>
                  <span className="text-small text-fg-muted">
                    {humanizeVerb(entry.verb)}
                    {entry.actor ? ` by ${entry.actor.display_name}` : ''}
                  </span>
                  <span className="text-small text-fg-muted">
                    {entry.project_name} ({entry.project_key})
                  </span>
                  <span className="ms-auto text-caption text-fg-muted">
                    {formatDateTime(entry.created_at)}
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

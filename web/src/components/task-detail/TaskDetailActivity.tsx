/** Activity feed with humanized verbs and field/attachment summaries. */
import { Button, Skeleton } from '@ui';
import { useTaskActivity } from '../../api/hooks';
import { formatRelativeTime } from '../../features/shared/dates';
import { Section } from './Section';

const VERB_LABELS: Record<string, string> = {
  'task.created': 'created this task',
  'task.field_changed': 'updated this task',
  'task.moved': 'moved this task',
  'task.deleted': 'deleted this task',
  'task.restored': 'restored this task',
  'comment.added': 'added a comment',
  'comment.edited': 'edited a comment',
  'comment.deleted': 'deleted a comment',
  'comment.resolved': 'resolved a comment thread',
  'comment.unresolved': 'reopened a comment thread',
  'attachment.added': 'attached a file',
  'attachment.deleted': 'removed an attachment',
  'task.tag_added': 'added a tag',
  'task.tag_removed': 'removed a tag',
  'task.watcher_added': 'added a watcher',
  'task.watcher_removed': 'removed a watcher',
  'task.assignee_added': 'added an assignee',
  'task.assignee_removed': 'removed an assignee',
  'task.assignee_primary_changed': 'changed the primary assignee',
  'task.relation_added': 'added a relation',
  'task.relation_removed': 'removed a relation',
  'task.unblocked': 'unblocked this task',
};

/** Human sentence fragment for an activity verb ("Alice created this task"). */
export function humanizeVerb(verb: string): string {
  const known = VERB_LABELS[verb];
  if (known !== undefined) return known;
  const pretty = verb.replace(/\./g, ' ').replace(/_/g, ' ');
  return pretty.charAt(0).toLowerCase() + pretty.slice(1);
}

const FIELD_LABELS: Record<string, string> = {
  title: 'Title',
  description: 'Description',
  priority: 'Priority',
  assignee_id: 'Assignee',
  assignee_ids: 'Assignees',
  due_date: 'Due date',
  start_date: 'Start date',
  estimate: 'Estimate',
  status_id: 'Status',
  is_milestone: 'Milestone',
  position_key: 'Position',
  custom_fields: 'Custom fields',
};

/** Attachment filename suffix for an attachment.* activity entry. */
export function attachmentFilenameText(changes: Record<string, unknown> | null): string {
  const filename = changes?.filename;
  return typeof filename === 'string' && filename !== '' ? ' (' + filename + ')' : '';
}

export function changedFieldsText(changes: Record<string, unknown> | null): string {
  if (changes === null) return '';
  const names = Object.keys(changes).map((key) => FIELD_LABELS[key] ?? key);
  return names.length === 0 ? '' : ' (' + names.join(', ') + ')';
}

export function TaskDetailActivity({ taskId }: { taskId: number }) {
  const activityQuery = useTaskActivity(taskId);
  const activityItems = [...(activityQuery.data?.items ?? [])].reverse();

  return (
    <Section title="Activity">
      {activityQuery.isError ? (
        <p className="flex items-center gap-2 text-small text-danger-700">
          <span>Could not load activity.</span>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => void activityQuery.refetch()}
          >
            Retry
          </Button>
        </p>
      ) : activityQuery.isLoading ? (
        <Skeleton lines={2} />
      ) : activityItems.length === 0 ? (
        <p className="text-small text-fg-muted">No activity yet.</p>
      ) : (
        <ul className="space-y-1.5">
          {activityItems.map((entry) => (
            <li key={entry.id} className="text-small text-fg">
              <span className="font-medium">{entry.actor?.display_name ?? 'System'}</span>{' '}
              {humanizeVerb(entry.verb)}
              {entry.verb === 'task.field_changed' ? changedFieldsText(entry.changes) : ''}
              {entry.verb.startsWith('attachment.') ? attachmentFilenameText(entry.changes) : ''}
              <span className="text-fg-muted" title={entry.created_at}>
                {' - ' + formatRelativeTime(entry.created_at)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

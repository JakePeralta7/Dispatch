import { Badge } from '@ui';
import { Diamond, Eye, ListTree, Lock, Paperclip } from 'lucide-react';
import type { TaskPriority, TaskRead } from '../../api/hooks';
import { formatISODate, isOverdueDate } from '../../features/shared/dates';

/** Shared task-card/table fragments; every field shown is API-provided. */

export function initialsFor(displayName: string): string {
  const parts = displayName.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return '?';
  if (parts.length === 1) return (parts[0] ?? '?').slice(0, 2).toUpperCase();
  return `${(parts[0] ?? '').charAt(0)}${(parts[parts.length - 1] ?? '').charAt(0)}`.toUpperCase();
}

const PRIORITY_VARIANTS: Record<TaskPriority, 'danger' | 'warning' | 'info' | 'neutral'> = {
  urgent: 'danger',
  high: 'warning',
  medium: 'info',
  low: 'neutral',
  none: 'neutral',
};

export function PriorityBadge({ priority }: { priority: TaskPriority }) {
  if (priority === 'none') return null;
  const label = priority.charAt(0).toUpperCase() + priority.slice(1);
  return <Badge variant={PRIORITY_VARIANTS[priority]}>{label}</Badge>;
}

export function assigneePeople(task: TaskRead): TaskRead['assignees'] {
  // Optional chain on purpose: a stale cache entry fetched before the API
  // returned the set must fall back, not throw on an absent field.
  if (task.assignees?.length > 0) return task.assignees;
  return task.assignee ? [{ user: task.assignee, is_primary: true }] : [];
}

/** Every assignee's display name, primary first (API order). */
export function assigneeNames(task: TaskRead): string {
  return assigneePeople(task)
    .map((entry) => entry.user.display_name)
    .join(', ');
}

/**
 * Overlapping avatar stack for a task's assignees, primary first. The
 * primary avatar carries a ring; the whole group is one labelled image for
 * screen readers and the title carries every name.
 */
export function AssigneeChip({ task, max = 3 }: { task: TaskRead; max?: number }) {
  const people = assigneePeople(task);
  if (people.length === 0) return null;
  const shown = people.slice(0, max);
  const extra = people.length - shown.length;
  const names = people.map((entry) => entry.user.display_name).join(', ');
  return (
    <span
      role="img"
      title={names}
      aria-label={`Assigned to ${names}`}
      className="inline-flex items-center -space-x-1.5"
    >
      {shown.map((entry) => (
        <span
          key={entry.user.id}
          title={`${entry.user.display_name}${entry.is_primary ? ' (primary)' : ''}`}
          className={
            entry.is_primary
              ? 'inline-flex h-6 w-6 items-center justify-center rounded-full bg-bg-muted text-caption font-semibold text-fg ring-2 ring-accent'
              : 'inline-flex h-6 w-6 items-center justify-center rounded-full bg-bg-muted text-caption font-semibold text-fg ring-2 ring-bg-surface'
          }
        >
          {initialsFor(entry.user.display_name)}
        </span>
      ))}
      {extra > 0 ? (
        <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-bg-muted text-caption font-semibold text-fg ring-2 ring-bg-surface">
          +{extra}
        </span>
      ) : null}
    </span>
  );
}

export function DueDateLabel({ dueDate }: { dueDate: string | null }) {
  if (!dueDate) return null;
  const overdue = isOverdueDate(dueDate);
  return (
    <time
      dateTime={dueDate}
      className={
        overdue
          ? 'font-mono font-medium tabular-nums text-danger-700'
          : 'font-mono tabular-nums text-fg-muted'
      }
    >
      {overdue ? 'Overdue · ' : ''}
      {formatISODate(dueDate)}
    </time>
  );
}

export function SubtaskRollup({ task }: { task: TaskRead }) {
  if (task.subtask_total <= 0) return null;
  return (
    <span
      className="inline-flex items-center gap-1 text-fg-muted"
      title={`${task.subtask_done} of ${task.subtask_total} subtasks done`}
    >
      <ListTree size={14} aria-hidden="true" />
      <span>
        {task.subtask_done}/{task.subtask_total}
      </span>
    </span>
  );
}

export function MilestoneBadge({ task }: { task: TaskRead }) {
  if (!task.is_milestone) return null;
  return (
    <Badge variant="info">
      <Diamond size={12} aria-hidden="true" />
      Milestone
    </Badge>
  );
}

export function BlockedBadge({ task }: { task: TaskRead }) {
  if (!task.is_blocked) return null;
  const label =
    task.blocked_by_count === 1
      ? '1 dependency relation'
      : `${task.blocked_by_count} dependency relations`;
  return (
    <Badge variant="warning" title={label}>
      <Lock size={12} aria-hidden="true" />
      Blocked
    </Badge>
  );
}

/** Compact approval state for board cards and list rows (EAB-103). */
export function ApprovalBadge({ task }: { task: TaskRead }) {
  // Optional fallback: a cached payload from before EAB-103 has no state.
  const state = task.approval_state ?? 'not_required';
  if (state === 'not_required' || state === 'cancelled') return null;
  if (state === 'pending') {
    return (
      <Badge variant="warning" title="Approval pending">
        Approval pending
      </Badge>
    );
  }
  if (state === 'changes_requested') {
    return <Badge variant="danger">Changes requested</Badge>;
  }
  if (state === 'rejected') return <Badge variant="danger">Approval rejected</Badge>;
  return <Badge variant="info">Approved</Badge>;
}

export function WatchingEye({ task }: { task: TaskRead }) {
  if (!task.watching) return null;
  return (
    <span className="inline-flex text-fg-muted" title="You are watching this task">
      <Eye size={14} aria-label="Watching" />
    </span>
  );
}

export function AttachmentCount({ task }: { task: TaskRead }) {
  if (!task.attachment_count || task.attachment_count <= 0) return null;
  const label =
    task.attachment_count === 1 ? '1 attachment' : `${String(task.attachment_count)} attachments`;
  return (
    <span className="inline-flex items-center gap-1 text-fg-muted" title={label}>
      <Paperclip size={14} aria-hidden="true" />
      <span>{task.attachment_count}</span>
    </span>
  );
}

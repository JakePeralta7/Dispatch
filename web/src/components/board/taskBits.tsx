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

export function AssigneeChip({ task }: { task: TaskRead }) {
  if (!task.assignee) return null;
  return (
    <span
      role="img"
      title={task.assignee.display_name}
      aria-label={`Assigned to ${task.assignee.display_name}`}
      className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-bg-muted text-caption font-semibold text-fg"
    >
      {initialsFor(task.assignee.display_name)}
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
      ? '1 blocking dependency'
      : `${task.blocked_by_count} blocking dependencies`;
  return (
    <Badge variant="warning" title={label}>
      <Lock size={12} aria-hidden="true" />
      Blocked
    </Badge>
  );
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

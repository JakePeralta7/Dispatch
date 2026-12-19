/** Subtask rollup list, completion toggles and the lazy new-subtask form. */
import { Badge, Button, Input } from '@ui';
import { Plus } from 'lucide-react';
import { lazy, Suspense } from 'react';
import { toast } from 'sonner';
import type { StatusSummary, TaskDetailRead, TaskPatchPayload, TaskRead } from '../../api/hooks';
import { Section } from './Section';

// The new-subtask form is the app's only React Hook Form + Zod consumer
// (Wave 4 pilot, T54). It is lazy-loaded behind the static shell below -
// the same seam pattern as the T43 RichTextEditor - so RHF/Zod stay out
// of the entry chunk. While the chunk loads, the shell preserves the
// form's layout and its empty-title semantics exactly (same flex row,
// same aria-label/placeholder, submit disabled) - only load timing
// differs, already precedented in this drawer by the editor seam.
const TaskDetailSubtaskForm = lazy(() => import('../TaskDetailSubtaskForm'));

/** Static shell shown while the subtask-form chunk loads. */
export function TaskDetailSubtaskFormShell() {
  return (
    <div className="flex items-center gap-2">
      <div className="min-w-0 flex-1">
        <Input aria-label="New subtask title" placeholder="New subtask title" disabled />
      </div>
      <Button type="button" size="sm" disabled>
        <Plus size={16} aria-hidden="true" />
        Add subtask
      </Button>
    </div>
  );
}

function sortedByPosition(statuses: readonly StatusSummary[]): StatusSummary[] {
  return [...statuses].sort((a, b) => {
    if (a.position_key !== b.position_key) return a.position_key < b.position_key ? -1 : 1;
    return a.id - b.id;
  });
}

/** First done-category status by position (the subtask "complete" target). */
function firstDoneStatus(statuses: readonly StatusSummary[]): StatusSummary | undefined {
  return sortedByPosition(statuses).find((status) => status.category === 'done');
}

/** The project default status (the subtask "reopen" target). */
function defaultStatus(statuses: readonly StatusSummary[]): StatusSummary | undefined {
  const ordered = sortedByPosition(statuses);
  return ordered.find((status) => status.is_default) ?? ordered[0];
}

export interface TaskDetailSubtasksProps {
  projectId: number;
  detail: TaskDetailRead;
  statuses: readonly StatusSummary[];
  readOnly: boolean;
  onOpenTask: (taskId: number) => void;
  patchSubtask: (variables: { taskId: number; payload: TaskPatchPayload }) => void;
}

export function TaskDetailSubtasks({
  projectId,
  detail,
  statuses,
  readOnly,
  onOpenTask,
  patchSubtask,
}: TaskDetailSubtasksProps) {
  const handleSubtaskToggle = (subtask: TaskRead, checked: boolean) => {
    const target = checked ? firstDoneStatus(statuses) : defaultStatus(statuses);
    if (target === undefined) {
      toast.error(
        checked
          ? 'This project has no done status to complete the subtask with.'
          : 'This project has no default status to reopen the subtask with.',
      );
      return;
    }
    patchSubtask({
      taskId: subtask.id,
      payload: { status_id: target.id, version: subtask.version },
    });
  };

  return (
    <Section title="Subtasks">
      <p className="text-small text-fg-muted">
        {String(detail.subtask_done) + '/' + String(detail.subtask_total) + ' done'}
      </p>
      {detail.subtasks.length === 0 ? (
        <p className="text-small text-fg-muted">No subtasks yet.</p>
      ) : (
        <ul className="space-y-1.5">
          {detail.subtasks.map((subtask) => (
            <li key={subtask.id} className="flex items-center gap-2">
              <input
                type="checkbox"
                aria-label={'Mark subtask ' + subtask.key + ' complete'}
                checked={subtask.status.category === 'done'}
                disabled={readOnly}
                onChange={(event) => handleSubtaskToggle(subtask, event.target.checked)}
              />
              <button
                type="button"
                className="text-left text-small font-medium text-fg hover:underline"
                aria-label={'Open subtask ' + subtask.key}
                onClick={() => onOpenTask(subtask.id)}
              >
                {subtask.key} - {subtask.title}
              </button>
              <Badge variant="neutral">{subtask.status.name}</Badge>
            </li>
          ))}
        </ul>
      )}
      {readOnly ? null : (
        <Suspense fallback={<TaskDetailSubtaskFormShell />}>
          <TaskDetailSubtaskForm projectId={projectId} parentTaskId={detail.id} />
        </Suspense>
      )}
    </Section>
  );
}

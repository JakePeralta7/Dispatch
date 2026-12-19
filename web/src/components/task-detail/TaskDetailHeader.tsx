/** Task title, status/priority, assignee and watch control. */
import { Button, Combobox, Field, Input, Select } from '@ui';
import { Eye, EyeOff } from 'lucide-react';
import { toast } from 'sonner';
import {
  type ProjectMemberRead,
  type StatusSummary,
  type TaskDetailRead,
  type TaskPatchPayload,
  useSetTaskWatcher,
} from '../../api/hooks';
import { TASK_PRIORITIES, TASK_PRIORITY_LABELS } from '../../features/task-vocabulary';
import type { TaskDrafts } from './useTaskDrafts';

export interface TaskDetailHeaderProps {
  projectId: number;
  detail: TaskDetailRead;
  statuses: readonly StatusSummary[];
  members: readonly ProjectMemberRead[];
  readOnly: boolean;
  meId: number | null;
  drafts: TaskDrafts;
  patchDetail: (partial: TaskPatchPayload, callbacks?: { onSuccess?: () => void }) => void;
}

export function TaskDetailHeader({
  projectId,
  detail,
  statuses,
  members,
  readOnly,
  meId,
  drafts,
  patchDetail,
}: TaskDetailHeaderProps) {
  const setWatcher = useSetTaskWatcher(projectId);
  const watchingMe = detail.watching;

  const commitTitle = () => {
    if (drafts.titleDraft === null) return;
    const trimmed = drafts.titleDraft.trim();
    if (trimmed === '' || trimmed === detail.title) return;
    patchDetail({ title: trimmed }, { onSuccess: () => drafts.setTitleDraft(null) });
  };

  return (
    <div className="space-y-3">
      <Field id="task-detail-title" label="Title">
        <Input
          aria-label="Title"
          value={drafts.titleDraft ?? detail.title}
          disabled={readOnly}
          onChange={(event) => drafts.setTitleDraft(event.target.value)}
          onBlur={commitTitle}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault();
              commitTitle();
            }
          }}
        />
      </Field>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Field id="task-detail-status" label="Status">
          <Select
            aria-label="Status"
            value={String(detail.status_id)}
            disabled={readOnly}
            onChange={(event) => {
              const statusId = Number.parseInt(event.target.value, 10);
              if (Number.isFinite(statusId) && statusId !== detail.status_id) {
                patchDetail({ status_id: statusId });
              }
            }}
          >
            {statuses.map((status) => (
              <option key={status.id} value={status.id}>
                {status.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field id="task-detail-priority" label="Priority">
          <Select
            aria-label="Priority"
            value={detail.priority}
            disabled={readOnly}
            onChange={(event) => {
              const priority = event.target.value as TaskPatchPayload['priority'];
              if (priority !== undefined && priority !== detail.priority) {
                patchDetail({ priority });
              }
            }}
          >
            {TASK_PRIORITIES.map((priority) => (
              <option key={priority} value={priority}>
                {TASK_PRIORITY_LABELS[priority]}
              </option>
            ))}
          </Select>
        </Field>
      </div>

      <div className="space-y-1.5">
        <span className="block text-sm font-medium text-fg-muted">Assignee</span>
        <Combobox
          aria-label="Assignee"
          placeholder="Unassigned"
          disabled={readOnly}
          value={detail.assignee_id === null ? '' : String(detail.assignee_id)}
          options={[
            { value: '', label: 'Unassigned' },
            ...members.map((member) => ({
              value: String(member.user_id),
              label: member.display_name,
              description: '@' + member.username,
            })),
          ]}
          onChange={(value) => {
            const assigneeId = value === '' ? null : Number.parseInt(value, 10);
            const current = detail.assignee_id;
            if (assigneeId !== current && (assigneeId === null || Number.isFinite(assigneeId))) {
              patchDetail({ assignee_id: assigneeId });
            }
          }}
        />
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant={watchingMe ? 'secondary' : 'ghost'}
          aria-pressed={watchingMe}
          aria-label={watchingMe ? 'Stop watching this task' : 'Watch this task'}
          disabled={meId === null}
          loading={setWatcher.isPending}
          onClick={() => {
            if (meId === null) return;
            setWatcher.mutate(
              { taskId: detail.id, userId: meId, watching: !watchingMe },
              {
                onError: (error) =>
                  toast.error(
                    error instanceof Error ? error.message : 'Could not update watching.',
                  ),
              },
            );
          }}
        >
          {watchingMe ? (
            <EyeOff size={16} aria-hidden="true" />
          ) : (
            <Eye size={16} aria-hidden="true" />
          )}
          {watchingMe ? 'Watching' : 'Watch'}
        </Button>
        <span className="text-small text-fg-muted">
          {detail.watchers.length === 0
            ? 'No watchers yet'
            : 'Watchers: ' + detail.watchers.map((watcher) => watcher.display_name).join(', ')}
        </span>
      </div>
    </div>
  );
}

/** Due/start dates and estimate, each committed on blur or by its button. */
import { Button, Field, FormField, Input, Switch } from '@ui';
import { toast } from 'sonner';
import type { ProjectMemberRead, TaskDetailRead, TaskPatchPayload } from '../../api/hooks';
import { Section } from './Section';
import { TaskApprovalPanel } from './TaskApprovalPanel';
import { TaskDetailCustomFields } from './TaskDetailCustomFields';
import { TaskDetailRecurrence } from './TaskDetailRecurrence';
import { TaskTimeTracking } from './TaskTimeTracking';
import type { TaskDrafts } from './useTaskDrafts';

export interface TaskDetailFieldsProps {
  detail: TaskDetailRead;
  readOnly: boolean;
  drafts: TaskDrafts;
  patchDetail: (partial: TaskPatchPayload, callbacks?: { onSuccess?: () => void }) => void;
  members: readonly ProjectMemberRead[];
}

export function TaskDetailFields({
  detail,
  readOnly,
  drafts,
  patchDetail,
  members,
}: TaskDetailFieldsProps) {
  const commitDueDate = () => {
    if (drafts.dueDraft === null) return;
    if (drafts.dueDraft === (detail.due_date ?? '')) return;
    patchDetail(
      { due_date: drafts.dueDraft === '' ? null : drafts.dueDraft },
      { onSuccess: () => drafts.setDueDraft(null) },
    );
  };

  const commitStartDate = () => {
    if (drafts.startDraft === null) return;
    if (drafts.startDraft === (detail.start_date ?? '')) return;
    patchDetail(
      { start_date: drafts.startDraft === '' ? null : drafts.startDraft },
      { onSuccess: () => drafts.setStartDraft(null) },
    );
  };

  const commitEstimate = () => {
    if (drafts.estimateDraft === null) return;
    const current = detail.estimate === null ? '' : String(detail.estimate);
    if (drafts.estimateDraft === current) return;
    if (drafts.estimateDraft.trim() === '') {
      patchDetail({ estimate: null }, { onSuccess: () => drafts.setEstimateDraft(null) });
      return;
    }
    const parsed = Number.parseInt(drafts.estimateDraft, 10);
    if (!Number.isFinite(parsed) || parsed < 0) {
      toast.error('Estimate must be a whole number of 0 or more.');
      return;
    }
    patchDetail({ estimate: parsed }, { onSuccess: () => drafts.setEstimateDraft(null) });
  };

  return (
    <>
      <Section title="Fields">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Field id="task-detail-due" label="Due date">
            <Input
              aria-label="Due date"
              type="date"
              value={drafts.dueDraft ?? detail.due_date ?? ''}
              disabled={readOnly}
              onChange={(event) => drafts.setDueDraft(event.target.value)}
              onBlur={commitDueDate}
            />
          </Field>
          <Field id="task-detail-start" label="Start date">
            <Input
              aria-label="Start date"
              type="date"
              value={drafts.startDraft ?? detail.start_date ?? ''}
              disabled={readOnly}
              onChange={(event) => drafts.setStartDraft(event.target.value)}
              onBlur={commitStartDate}
            />
          </Field>
          <FormField
            id="task-detail-estimate"
            label="Estimate"
            type="number"
            min={0}
            step={1}
            value={
              drafts.estimateDraft ?? (detail.estimate === null ? '' : String(detail.estimate))
            }
            disabled={readOnly}
            onChange={drafts.setEstimateDraft}
          />
        </div>
        <div className="flex items-center gap-3">
          <Switch
            id="task-detail-milestone"
            aria-label="Milestone"
            checked={detail.is_milestone}
            disabled={readOnly}
            onCheckedChange={(checked) => {
              if (checked && detail.due_date === null) {
                toast.error('Set a due date before marking this task as a milestone.');
                return;
              }
              patchDetail({ is_milestone: checked });
            }}
          />
          <span className="space-y-0.5">
            <label htmlFor="task-detail-milestone" className="block text-sm font-medium text-fg">
              Milestone
            </label>
            <span className="block text-caption text-fg-muted">
              A checkpoint rather than a unit of work; it needs a due date.
            </span>
          </span>
        </div>
        {drafts.estimateDraft !== null ? (
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={readOnly}
            onClick={commitEstimate}
          >
            Save estimate
          </Button>
        ) : null}
      </Section>
      <TaskDetailCustomFields detail={detail} readOnly={readOnly} patchDetail={patchDetail} />
      <TaskDetailRecurrence task={detail} readOnly={readOnly} onPatch={patchDetail} />
      <TaskApprovalPanel
        projectId={detail.project_id}
        detail={detail}
        members={members}
        readOnly={readOnly}
      />
      <TaskTimeTracking detail={detail} readOnly={readOnly} />
    </>
  );
}

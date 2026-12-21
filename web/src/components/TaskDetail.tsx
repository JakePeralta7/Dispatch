/**
 * TaskDetail: the full task slideover (Task 10). Mounted by ProjectPage
 * only while a task is selected (row click or ?task= deep link) and keyed
 * by task id there, so every open starts from fresh draft state.
 *
 * Editing model: status/priority/assignee patch immediately with the
 * detail version; title and date/estimate fields commit on blur/Enter;
 * the description editor has an explicit Save with a dirty indicator.
 * A 409 version_conflict anywhere surfaces ConflictPanel with Reload
 * (confirming before discarding dirty local edits). Viewers are
 * read-only except for watching/unwatching themselves.
 *
 * This module is the shell: data loading, the patch plumbing and the
 * discard confirmations. The section boundaries, the header, the tag
 * block and the draft state live in ./task-detail/* so each has one owner.
 */

import { Alert, Badge, ErrorState, Skeleton, Slideover } from '@ui';
import type { ReactNode } from 'react';
import { toast } from 'sonner';
import {
  type PatchTaskVariables,
  type ProjectMemberRead,
  type StatusSummary,
  type TaskDetailRead,
  type TaskPatchPayload,
  useMe,
  usePatchTask,
  useTaskDetail,
} from '../api/hooks';
import type { AttachmentUploader } from '../api/upload';
import { normalizeEditorJson } from './RichTextEditor';
import { TaskAttachments } from './TaskAttachments';
import { TaskConflictPanel } from './task-detail/TaskConflictPanel';
import { TaskDetailActivity } from './task-detail/TaskDetailActivity';
import { TaskDetailComments } from './task-detail/TaskDetailComments';
import { TaskDetailDescription } from './task-detail/TaskDetailDescription';
import { TaskDetailFields } from './task-detail/TaskDetailFields';
import { TaskDetailHeader } from './task-detail/TaskDetailHeader';
import { TaskDetailRelations } from './task-detail/TaskDetailRelations';
import { TaskDetailSubtasks } from './task-detail/TaskDetailSubtasks';
import { TaskDetailTags } from './task-detail/TaskDetailTags';
import { TaskTimeTracking } from './task-detail/TaskTimeTracking';
import { useTaskDetailConfirmations } from './task-detail/useTaskDetailConfirmations';
import { useTaskDrafts } from './task-detail/useTaskDrafts';
import { useTaskPatchErrors } from './task-detail/useTaskPatchErrors';

export { TaskDetailSubtaskFormShell } from './task-detail/TaskDetailSubtasks';

export interface TaskDetailProps {
  projectId: number;
  taskId: number;
  statuses: readonly StatusSummary[];
  members: readonly ProjectMemberRead[];
  readOnly: boolean;
  readOnlyReason?: string;
  onClose: () => void;
  onOpenTask: (taskId: number) => void;
  /** Injectable attachment uploader seam (tests); defaults to XHR. */
  attachmentUploader?: AttachmentUploader;
  /** Optional extra controls rendered under the header (page-owned). */
  actions?: (task: TaskDetailRead) => ReactNode;
}

export function TaskDetail({
  projectId,
  taskId,
  statuses,
  members,
  readOnly,
  readOnlyReason,
  onClose,
  onOpenTask,
  attachmentUploader,
  actions,
}: TaskDetailProps) {
  const me = useMe();
  const meId = me.data?.id ?? null;
  const detailQuery = useTaskDetail(taskId);
  const detail = detailQuery.data;
  const patchTask = usePatchTask(projectId);
  const drafts = useTaskDrafts(detail);
  const errors = useTaskPatchErrors({
    patch: (taskId, payload) => patchTask.mutateAsync({ taskId, payload }),
    version: (partial) => (typeof partial.version === 'number' ? partial.version : detail?.version),
  });
  const patchDetail = (partial: TaskPatchPayload, callbacks?: { onSuccess?: () => void }) => {
    if (detail === undefined) return;
    patchTask.mutate(
      { taskId: detail.id, payload: { ...partial, version: detail.version } },
      {
        onSuccess: () => callbacks?.onSuccess?.(),
        onError: (error) =>
          errors.handleError(error, 'Could not save the task.', partial, detail.id),
      },
    );
  };
  const patchSubtask = (variables: PatchTaskVariables) =>
    patchTask.mutate(variables, {
      onError: (error) =>
        errors.handleError(
          error,
          'Could not update the subtask.',
          variables.payload,
          variables.taskId,
        ),
    });
  const saveDescription = () => {
    if (detail === undefined || !drafts.descriptionDirty) return;
    drafts.setDescriptionSaving(true);
    patchTask.mutate(
      {
        taskId: detail.id,
        payload: {
          description_json: normalizeEditorJson(drafts.descriptionValue),
          version: detail.version,
        },
      },
      {
        onSuccess: () => {
          drafts.setDescriptionDraft(undefined);
          toast.success('Description saved');
        },
        onError: (error) => errors.handleError(error, 'Could not save the description.'),
        onSettled: () => drafts.setDescriptionSaving(false),
      },
    );
  };

  const doReload = async () => {
    errors.clearConflict();
    drafts.resetDrafts();
    // Remount the description editor only AFTER the refetch resolves, so
    // its initialJson is the reloaded document, not the cached stale one.
    const result = await detailQuery.refetch();
    if (result.data !== undefined) {
      drafts.bumpEditorNonce();
    }
  };

  const confirmations = useTaskDetailConfirmations({
    anyDirty: drafts.anyDirty,
    onClose,
    onReload: doReload,
  });

  return (
    <>
      <Slideover
        isOpen={true}
        onClose={confirmations.requestClose}
        title={detail?.key ?? 'Task detail'}
        subtitle={
          detail === undefined ? undefined : (
            <span className="inline-flex items-center gap-2">
              <span>{detail.status.name}</span>
              {detail.is_milestone ? <Badge variant="info">Milestone</Badge> : null}
              {detail.is_blocked ? <Badge variant="warning">Blocked</Badge> : null}
              {detail.watching ? <Badge variant="info">Watching</Badge> : null}
            </span>
          )
        }
        size="lg"
      >
        {detailQuery.isLoading || detail === undefined ? (
          detailQuery.isError ? (
            <ErrorState
              error={detailQuery.error}
              title="Unable to load this task"
              onRetry={() => void detailQuery.refetch()}
            />
          ) : (
            <Skeleton lines={5} />
          )
        ) : (
          <div className="space-y-6">
            {readOnly ? (
              <Alert variant="warning" role="status">
                {readOnlyReason ?? 'This task is read-only for you.'} You can still watch it.
              </Alert>
            ) : null}

            {errors.blockedDialog}

            <TaskConflictPanel
              message={errors.conflictMessage}
              onReload={confirmations.requestReload}
            />

            <TaskDetailHeader
              projectId={projectId}
              detail={detail}
              statuses={statuses}
              members={members}
              readOnly={readOnly}
              meId={meId}
              drafts={drafts}
              patchDetail={patchDetail}
            />

            {actions?.(detail)}

            <TaskDetailDescription
              taskId={taskId}
              detail={detail}
              readOnly={readOnly}
              drafts={drafts}
              onSave={saveDescription}
            />

            <TaskDetailFields
              detail={detail}
              readOnly={readOnly}
              drafts={drafts}
              patchDetail={patchDetail}
              members={members}
            />

            <TaskAttachments
              taskId={taskId}
              projectId={projectId}
              readOnly={readOnly}
              meId={meId}
              myRole={members.find((member) => member.user_id === meId)?.role ?? null}
              uploader={attachmentUploader}
            />

            <TaskDetailSubtasks
              projectId={projectId}
              detail={detail}
              statuses={statuses}
              readOnly={readOnly}
              onOpenTask={onOpenTask}
              patchSubtask={patchSubtask}
            />

            <TaskDetailTags projectId={projectId} detail={detail} readOnly={readOnly} />

            <TaskDetailRelations
              projectId={projectId}
              detail={detail}
              readOnly={readOnly}
              onOpenTask={onOpenTask}
            />

            <TaskTimeTracking detail={detail} readOnly={readOnly} />

            <TaskDetailComments taskId={taskId} readOnly={readOnly} meId={meId} drafts={drafts} />

            <TaskDetailActivity taskId={taskId} />
          </div>
        )}
      </Slideover>
      {confirmations.dialogs}
    </>
  );
}

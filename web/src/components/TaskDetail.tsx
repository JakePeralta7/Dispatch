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
 */

import { useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Badge,
  Button,
  Combobox,
  ConfirmDialog,
  ConflictPanel,
  ErrorState,
  Field,
  FormField,
  Input,
  MultiSelect,
  Select,
  Skeleton,
  Slideover,
} from '@ui';
import { applyServerFieldErrors, RhfField, zodResolver } from '@ui/forms';
import { Eye, EyeOff, Pencil, Plus, Trash2, X } from 'lucide-react';
import { type FormEvent, type ReactNode, useState } from 'react';
import { useForm } from 'react-hook-form';
import { toast } from 'sonner';
import { z } from 'zod';
import { ApiError } from '../api/client';
import {
  type CommentRead,
  fetchTaskByKey,
  type ProjectMemberRead,
  type RelationRead,
  type StatusSummary,
  type TaskKeyRead,
  type TaskPatchPayload,
  type TaskRead,
  taskDetailPrefixQueryKey,
  useAttachTaskTag,
  useCreateComment,
  useCreateTag,
  useCreateTask,
  useCreateTaskRelation,
  useDeleteComment,
  useDeleteTaskRelation,
  useDetachTaskTag,
  useMe,
  usePatchTask,
  useSetTaskWatcher,
  useTaskActivity,
  useTaskComments,
  useTaskDetail,
  useUpdateComment,
  useWorkspaceTags,
} from '../api/hooks';
import type { AttachmentUploader } from '../api/upload';
import { formatISODate } from '../features/shared/dates';
import { initialsFor } from './board/taskBits';
import { type EditorJson, normalizeEditorJson, RichTextEditor } from './RichTextEditor';
import { TaskAttachments } from './TaskAttachments';

/** Compact relative time ("just now", "5m ago", "3d ago") for timelines. */
export function formatRelativeTime(iso: string, now: Date = new Date()): string {
  const diffSeconds = Math.floor((now.getTime() - new Date(iso).getTime()) / 1000);
  if (diffSeconds < 60) return 'just now';
  const minutes = Math.floor(diffSeconds / 60);
  if (minutes < 60) return String(minutes) + 'm ago';
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return String(hours) + 'h ago';
  const days = Math.floor(hours / 24);
  if (days < 30) return String(days) + 'd ago';
  return formatISODate(iso.slice(0, 10));
}

const VERB_LABELS: Record<string, string> = {
  'task.created': 'created this task',
  'task.field_changed': 'updated this task',
  'task.moved': 'moved this task',
  'task.deleted': 'deleted this task',
  'task.restored': 'restored this task',
  'comment.added': 'added a comment',
  'comment.edited': 'edited a comment',
  'comment.deleted': 'deleted a comment',
  'attachment.added': 'attached a file',
  'attachment.deleted': 'removed an attachment',
  'task.tag_added': 'added a tag',
  'task.tag_removed': 'removed a tag',
  'task.watcher_added': 'added a watcher',
  'task.watcher_removed': 'removed a watcher',
  'task.relation_added': 'added a relation',
  'task.relation_removed': 'removed a relation',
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
  due_date: 'Due date',
  start_date: 'Start date',
  estimate: 'Estimate',
  status_id: 'Status',
  position_key: 'Position',
  custom_fields: 'Custom fields',
};

/**
 * Names of fields a task.field_changed event touched. Values are never
 * shown (description changes are recorded as a boolean marker only).
 */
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

function sortedByPosition(statuses: readonly StatusSummary[]): StatusSummary[] {
  return [...statuses].sort((a, b) => {
    if (a.position_key !== b.position_key) return a.position_key < b.position_key ? -1 : 1;
    return a.id - b.id;
  });
}

/** First done-category status by position (the subtask "complete" target). */
export function firstDoneStatus(statuses: readonly StatusSummary[]): StatusSummary | undefined {
  return sortedByPosition(statuses).find((status) => status.category === 'done');
}

/** The project default status (the subtask "reopen" target). */
export function defaultStatus(statuses: readonly StatusSummary[]): StatusSummary | undefined {
  const ordered = sortedByPosition(statuses);
  return ordered.find((status) => status.is_default) ?? ordered[0];
}

const PRIORITIES = ['none', 'low', 'medium', 'high', 'urgent'] as const;

/**
 * New-subtask form schema (Wave 4 RHF pilot, T54): mirrors the server's
 * Title500 (strip_whitespace, min 1, max 500 — app/schemas/common.py).
 * The min message is new validation copy: the manual form silently kept
 * submit disabled on an empty title and never explained why.
 */
const newSubtaskSchema = z.object({
  title: z
    .string()
    .trim()
    .min(1, 'Enter a subtask title.')
    .max(500, 'Subtask title must be 500 characters or fewer.'),
});
type NewSubtaskValues = z.infer<typeof newSubtaskSchema>;

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-semibold text-fg">{title}</h3>
      {children}
    </section>
  );
}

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
}: TaskDetailProps) {
  const queryClient = useQueryClient();
  const me = useMe();
  const meId = me.data?.id ?? null;
  const detailQuery = useTaskDetail(taskId);
  const commentsQuery = useTaskComments(taskId);
  const activityQuery = useTaskActivity(taskId);
  const detail = detailQuery.data;
  const tagsQuery = useWorkspaceTags(detail?.workspace_id ?? null);

  const patchTask = usePatchTask(projectId);
  const setWatcher = useSetTaskWatcher(projectId);
  const createTask = useCreateTask(projectId);
  const createTag = useCreateTag(detail?.workspace_id ?? -1);
  const attachTag = useAttachTaskTag(projectId);
  const detachTag = useDetachTaskTag(projectId);
  const createRelation = useCreateTaskRelation(projectId);
  const deleteRelation = useDeleteTaskRelation(projectId);
  const createComment = useCreateComment(taskId);
  const updateComment = useUpdateComment(taskId);
  const deleteComment = useDeleteComment(taskId);

  const [conflictMessage, setConflictMessage] = useState<string | null>(null);
  const [reloadConfirmOpen, setReloadConfirmOpen] = useState(false);
  const [closeConfirmOpen, setCloseConfirmOpen] = useState(false);
  const [deleteCommentId, setDeleteCommentId] = useState<number | null>(null);

  const [titleDraft, setTitleDraft] = useState<string | null>(null);
  const [dueDraft, setDueDraft] = useState<string | null>(null);
  const [startDraft, setStartDraft] = useState<string | null>(null);
  const [estimateDraft, setEstimateDraft] = useState<string | null>(null);
  const [descriptionDraft, setDescriptionDraft] = useState<EditorJson | null | undefined>(
    undefined,
  );
  const [editorNonce, setEditorNonce] = useState(0);
  const [descriptionSaving, setDescriptionSaving] = useState(false);

  const newSubtaskForm = useForm<NewSubtaskValues>({
    resolver: zodResolver(newSubtaskSchema),
    defaultValues: { title: '' },
    mode: 'onChange',
  });
  const newSubtaskTitle = newSubtaskForm.watch('title');
  const [relationKey, setRelationKey] = useState('');
  const [relationKind, setRelationKind] = useState<'blocks' | 'related'>('blocks');
  const [relationError, setRelationError] = useState<string | null>(null);
  const [relationResolving, setRelationResolving] = useState(false);
  const [newTagName, setNewTagName] = useState('');

  const [composerDraft, setComposerDraft] = useState<EditorJson | null>(null);
  const [composerNonce, setComposerNonce] = useState(0);
  const [editingCommentId, setEditingCommentId] = useState<number | null>(null);
  const [commentEditDraft, setCommentEditDraft] = useState<EditorJson | null | undefined>(
    undefined,
  );

  const handlePatchError = (error: unknown, fallback: string) => {
    if (error instanceof ApiError && (error.status === 409 || error.code === 'version_conflict')) {
      setConflictMessage(
        error.message || 'This task changed on the server. Reload to see the latest version.',
      );
    } else {
      toast.error(error instanceof Error ? error.message : fallback);
    }
  };

  const patchDetail = (partial: TaskPatchPayload, callbacks?: { onSuccess?: () => void }) => {
    if (detail === undefined) return;
    patchTask.mutate(
      { taskId: detail.id, payload: { ...partial, version: detail.version } },
      {
        onSuccess: () => callbacks?.onSuccess?.(),
        onError: (error) => handlePatchError(error, 'Could not save the task.'),
      },
    );
  };

  const descriptionValue =
    descriptionDraft !== undefined ? descriptionDraft : (detail?.description_json ?? null);
  const descriptionDirty =
    detail !== undefined &&
    JSON.stringify(normalizeEditorJson(descriptionValue)) !==
      JSON.stringify(normalizeEditorJson(detail.description_json));
  const titleDirty =
    detail !== undefined &&
    titleDraft !== null &&
    titleDraft.trim() !== '' &&
    titleDraft.trim() !== detail.title;
  const dateDirty =
    detail !== undefined &&
    ((dueDraft !== null && dueDraft !== (detail.due_date ?? '')) ||
      (startDraft !== null && startDraft !== (detail.start_date ?? '')) ||
      (estimateDraft !== null &&
        estimateDraft !== (detail.estimate === null ? '' : String(detail.estimate))));
  // Comment composer text and any open inline comment-edit session also
  // count as unsaved work: closing must confirm before discarding them.
  const composerDirty = normalizeEditorJson(composerDraft) !== null;
  const commentEditActive = editingCommentId !== null;
  const anyDirty =
    descriptionDirty || titleDirty || dateDirty || composerDirty || commentEditActive;

  const resetDrafts = () => {
    setTitleDraft(null);
    setDueDraft(null);
    setStartDraft(null);
    setEstimateDraft(null);
    setDescriptionDraft(undefined);
  };

  const doReload = async () => {
    setConflictMessage(null);
    resetDrafts();
    // Remount the description editor only AFTER the refetch resolves, so
    // its initialJson is the reloaded document, not the cached stale one.
    const result = await detailQuery.refetch();
    if (result.data !== undefined) {
      setEditorNonce((nonce) => nonce + 1);
    }
  };

  const handleReloadClick = () => {
    if (anyDirty) {
      setReloadConfirmOpen(true);
    } else {
      void doReload();
    }
  };

  const handleCloseRequest = () => {
    if (anyDirty) {
      setCloseConfirmOpen(true);
    } else {
      onClose();
    }
  };

  const commitTitle = () => {
    if (detail === undefined || titleDraft === null) return;
    const trimmed = titleDraft.trim();
    if (trimmed === '' || trimmed === detail.title) return;
    patchDetail({ title: trimmed }, { onSuccess: () => setTitleDraft(null) });
  };

  const commitDueDate = () => {
    if (detail === undefined || dueDraft === null) return;
    if (dueDraft === (detail.due_date ?? '')) return;
    patchDetail(
      { due_date: dueDraft === '' ? null : dueDraft },
      { onSuccess: () => setDueDraft(null) },
    );
  };

  const commitStartDate = () => {
    if (detail === undefined || startDraft === null) return;
    if (startDraft === (detail.start_date ?? '')) return;
    patchDetail(
      { start_date: startDraft === '' ? null : startDraft },
      { onSuccess: () => setStartDraft(null) },
    );
  };

  const commitEstimate = () => {
    if (detail === undefined || estimateDraft === null) return;
    const current = detail.estimate === null ? '' : String(detail.estimate);
    if (estimateDraft === current) return;
    if (estimateDraft.trim() === '') {
      patchDetail({ estimate: null }, { onSuccess: () => setEstimateDraft(null) });
      return;
    }
    const parsed = Number.parseInt(estimateDraft, 10);
    if (!Number.isFinite(parsed) || parsed < 0) {
      toast.error('Estimate must be a whole number of 0 or more.');
      return;
    }
    patchDetail({ estimate: parsed }, { onSuccess: () => setEstimateDraft(null) });
  };

  const saveDescription = () => {
    if (detail === undefined || !descriptionDirty) return;
    setDescriptionSaving(true);
    patchTask.mutate(
      {
        taskId: detail.id,
        payload: {
          description_json: normalizeEditorJson(descriptionValue),
          version: detail.version,
        },
      },
      {
        onSuccess: () => {
          setDescriptionDraft(undefined);
          toast.success('Description saved');
        },
        onError: (error) => handlePatchError(error, 'Could not save the description.'),
        onSettled: () => setDescriptionSaving(false),
      },
    );
  };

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
    patchTask.mutate(
      {
        taskId: subtask.id,
        payload: { status_id: target.id, version: subtask.version },
      },
      {
        onError: (error) => handlePatchError(error, 'Could not update the subtask.'),
      },
    );
  };

  const handleAddSubtask = newSubtaskForm.handleSubmit((values) => {
    if (detail === undefined) return;
    createTask.mutate(
      { title: values.title, parent_task_id: detail.id },
      {
        onSuccess: () => {
          newSubtaskForm.reset();
          void queryClient.invalidateQueries({ queryKey: taskDetailPrefixQueryKey });
        },
        onError: (error) => {
          // 422 field errors land on the field (first-error focus via the
          // bridge mapper); errors without usable fields keep the prior
          // toast behaviour byte-for-byte.
          if (error instanceof ApiError && error.fields !== undefined) {
            if (
              applyServerFieldErrors(newSubtaskForm, error.fields, { order: ['title'] }) !== null
            ) {
              return;
            }
          }
          toast.error(error instanceof Error ? error.message : 'Could not add the subtask.');
        },
      },
    );
  });

  const handleTagsChange = (next: string[]) => {
    if (detail === undefined) return;
    const selected = detail.tags.map((tag) => String(tag.id));
    for (const tagId of next.filter((id) => !selected.includes(id))) {
      attachTag.mutate(
        { taskId: detail.id, tagId: Number(tagId) },
        {
          onError: (error) =>
            toast.error(error instanceof Error ? error.message : 'Could not add the tag.'),
        },
      );
    }
    for (const tagId of selected.filter((id) => !next.includes(id))) {
      detachTag.mutate(
        { taskId: detail.id, tagId: Number(tagId) },
        {
          onError: (error) =>
            toast.error(error instanceof Error ? error.message : 'Could not remove the tag.'),
        },
      );
    }
  };

  const handleAddTag = (event: FormEvent) => {
    event.preventDefault();
    if (detail === undefined) return;
    const trimmed = newTagName.trim();
    if (trimmed === '') return;
    createTag.mutate(
      { name: trimmed },
      {
        onSuccess: (tag) => {
          attachTag.mutate({ taskId: detail.id, tagId: tag.id });
          setNewTagName('');
        },
        onError: (error) => {
          // tag_exists: attach the existing workspace tag with this name.
          if (error instanceof ApiError && error.code === 'tag_exists') {
            const existing = (tagsQuery.data?.items ?? []).find((tag) => tag.name === trimmed);
            if (existing !== undefined) {
              attachTag.mutate({ taskId: detail.id, tagId: existing.id });
              setNewTagName('');
              return;
            }
          }
          toast.error(error instanceof Error ? error.message : 'Could not create the tag.');
        },
      },
    );
  };

  const handleAddRelation = async (event: FormEvent) => {
    event.preventDefault();
    if (detail === undefined) return;
    const key = relationKey.trim();
    if (key === '') {
      setRelationError('Enter the key of a task in this project, for example DSP-5.');
      return;
    }
    setRelationError(null);
    setRelationResolving(true);
    let target: TaskKeyRead;
    try {
      // Server-side by-key resolution: subtasks and tasks beyond any
      // fetched list resolve too, and the 404 copy is honest everywhere.
      target = await fetchTaskByKey(projectId, key);
    } catch (error) {
      setRelationResolving(false);
      if (error instanceof ApiError) {
        setRelationError(error.message);
      } else {
        toast.error(error instanceof Error ? error.message : 'Could not look up that task.');
      }
      return;
    }
    setRelationResolving(false);
    if (target.id === detail.id) {
      setRelationError('A task cannot relate to itself.');
      return;
    }
    createRelation.mutate(
      {
        taskId: detail.id,
        payload: { related_task_id: target.id, relation: relationKind },
      },
      {
        onSuccess: () => setRelationKey(''),
        onError: (error) => {
          if (error instanceof ApiError && error.status === 409) {
            setRelationError(error.message);
          } else {
            toast.error(error instanceof Error ? error.message : 'Could not add the relation.');
          }
        },
      },
    );
  };

  const handlePostComment = () => {
    const bodyJson = normalizeEditorJson(composerDraft);
    if (bodyJson === null) return;
    createComment.mutate(bodyJson, {
      onSuccess: () => {
        setComposerDraft(null);
        setComposerNonce((nonce) => nonce + 1);
      },
      onError: (error) =>
        toast.error(error instanceof Error ? error.message : 'Could not post the comment.'),
    });
  };

  const handleSaveCommentEdit = (comment: CommentRead) => {
    const bodyJson = commentEditDraft === undefined ? comment.body_json : commentEditDraft;
    updateComment.mutate(
      { commentId: comment.id, bodyJson },
      {
        onSuccess: () => {
          setEditingCommentId(null);
          setCommentEditDraft(undefined);
        },
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not save the comment.'),
      },
    );
  };

  const handleDeleteRelation = (relation: RelationRead) => {
    if (detail === undefined) return;
    deleteRelation.mutate(
      { taskId: detail.id, relationId: relation.id },
      {
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not remove the relation.'),
      },
    );
  };

  const watchingMe = detail?.watching ?? false;
  const activityItems = [...(activityQuery.data?.items ?? [])].reverse();

  return (
    <>
      <Slideover
        isOpen={true}
        onClose={handleCloseRequest}
        title={detail?.key ?? 'Task detail'}
        subtitle={
          detail === undefined ? undefined : (
            <span className="inline-flex items-center gap-2">
              <span>{detail.status.name}</span>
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

            {conflictMessage !== null ? (
              <ConflictPanel>
                <span className="flex flex-wrap items-center gap-3">
                  <span>{conflictMessage}</span>
                  <Button type="button" size="sm" variant="secondary" onClick={handleReloadClick}>
                    Reload
                  </Button>
                </span>
              </ConflictPanel>
            ) : null}

            <div className="space-y-3">
              <Field id="task-detail-title" label="Title">
                <Input
                  aria-label="Title"
                  value={titleDraft ?? detail.title}
                  disabled={readOnly}
                  onChange={(event) => setTitleDraft(event.target.value)}
                  onBlur={commitTitle}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') {
                      event.preventDefault();
                      commitTitle();
                    }
                  }}
                />
              </Field>

              <div className="grid grid-cols-2 gap-3">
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
                    {PRIORITIES.map((priority) => (
                      <option key={priority} value={priority}>
                        {priority === 'none'
                          ? 'None'
                          : priority.charAt(0).toUpperCase() + priority.slice(1)}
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
                    if (
                      assigneeId !== current &&
                      (assigneeId === null || Number.isFinite(assigneeId))
                    ) {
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
                    : 'Watchers: ' +
                      detail.watchers.map((watcher) => watcher.display_name).join(', ')}
                </span>
              </div>
            </div>

            <Section title="Description">
              <RichTextEditor
                key={'description-' + String(taskId) + '-' + String(editorNonce)}
                initialJson={detail.description_json}
                editable={!readOnly}
                ariaLabel="Description"
                placeholder="Add a description..."
                onChange={(json) => setDescriptionDraft(json)}
              />
              {readOnly ? null : (
                <div className="flex items-center gap-3">
                  <Button
                    type="button"
                    size="sm"
                    disabled={!descriptionDirty}
                    loading={descriptionSaving}
                    onClick={saveDescription}
                  >
                    Save description
                  </Button>
                  {descriptionDirty ? (
                    <span className="text-small text-fg-muted" role="status">
                      Unsaved changes
                    </span>
                  ) : null}
                </div>
              )}
            </Section>

            <Section title="Fields">
              <div className="grid grid-cols-3 gap-3">
                <Field id="task-detail-due" label="Due date">
                  <Input
                    aria-label="Due date"
                    type="date"
                    value={dueDraft ?? detail.due_date ?? ''}
                    disabled={readOnly}
                    onChange={(event) => setDueDraft(event.target.value)}
                    onBlur={commitDueDate}
                  />
                </Field>
                <Field id="task-detail-start" label="Start date">
                  <Input
                    aria-label="Start date"
                    type="date"
                    value={startDraft ?? detail.start_date ?? ''}
                    disabled={readOnly}
                    onChange={(event) => setStartDraft(event.target.value)}
                    onBlur={commitStartDate}
                  />
                </Field>
                <FormField
                  id="task-detail-estimate"
                  label="Estimate"
                  type="number"
                  min={0}
                  step={1}
                  value={estimateDraft ?? (detail.estimate === null ? '' : String(detail.estimate))}
                  disabled={readOnly}
                  onChange={setEstimateDraft}
                />
              </div>
              {estimateDraft !== null ? (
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

            <TaskAttachments
              taskId={taskId}
              projectId={projectId}
              readOnly={readOnly}
              meId={meId}
              myRole={members.find((member) => member.user_id === meId)?.role ?? null}
              uploader={attachmentUploader}
            />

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
                <form onSubmit={handleAddSubtask} className="flex items-center gap-2">
                  <RhfField
                    name="title"
                    control={newSubtaskForm.control}
                    id="task-detail-new-subtask-title"
                    className="min-w-0 flex-1"
                  >
                    {(field) => (
                      <Input
                        ref={field.ref}
                        id={field.id}
                        name={field.name}
                        aria-label="New subtask title"
                        placeholder="New subtask title"
                        value={field.value}
                        onChange={field.onChange}
                        onBlur={field.onBlur}
                        aria-invalid={field.invalid || undefined}
                        aria-describedby={field.describedBy}
                      />
                    )}
                  </RhfField>
                  <Button
                    type="submit"
                    size="sm"
                    disabled={!newSubtaskTitle.trim()}
                    loading={createTask.isPending}
                  >
                    <Plus size={16} aria-hidden="true" />
                    Add subtask
                  </Button>
                </form>
              )}
            </Section>

            <div className="space-y-2">
              <span className="block text-sm font-medium text-fg-muted">Tags</span>
              <MultiSelect
                aria-label="Tags"
                placeholder="Select tags..."
                disabled={readOnly}
                multiple={true}
                value={detail.tags.map((tag) => String(tag.id))}
                options={[
                  ...(tagsQuery.data?.items ?? []),
                  ...detail.tags.filter(
                    (tag) => !(tagsQuery.data?.items ?? []).some((known) => known.id === tag.id),
                  ),
                ].map((tag) => ({
                  value: String(tag.id),
                  label: tag.name,
                }))}
                onChange={handleTagsChange}
              />
              {readOnly ? null : (
                <form onSubmit={handleAddTag} className="flex items-center gap-2">
                  <Input
                    aria-label="New tag name"
                    placeholder="New tag name"
                    value={newTagName}
                    onChange={(event) => setNewTagName(event.target.value)}
                  />
                  <Button
                    type="submit"
                    size="sm"
                    variant="secondary"
                    disabled={!newTagName.trim()}
                    loading={createTag.isPending}
                  >
                    Add tag
                  </Button>
                </form>
              )}
            </div>

            <Section title="Relations">
              {detail.relations.length === 0 ? (
                <p className="text-small text-fg-muted">No relations yet.</p>
              ) : (
                <ul className="space-y-1.5">
                  {detail.relations.map((relation) => (
                    <li key={relation.id} className="flex items-center gap-2">
                      <Badge variant="neutral">
                        {relation.direction === 'blocks'
                          ? 'Blocks'
                          : relation.direction === 'blocked_by'
                            ? 'Blocked by'
                            : 'Related'}
                      </Badge>
                      <button
                        type="button"
                        className="text-left text-small font-medium text-fg hover:underline"
                        aria-label={'Open related task ' + relation.other_key}
                        onClick={() => onOpenTask(relation.other_task_id)}
                      >
                        {relation.other_key} - {relation.other_title}
                      </button>
                      {readOnly ? null : (
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          aria-label={'Remove relation with ' + relation.other_key}
                          disabled={deleteRelation.isPending}
                          onClick={() => handleDeleteRelation(relation)}
                        >
                          <X size={16} aria-hidden="true" />
                        </Button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              {readOnly ? null : (
                <form
                  onSubmit={(event) => {
                    void handleAddRelation(event);
                  }}
                  className="space-y-2"
                >
                  <div className="grid grid-cols-2 gap-3">
                    <Field id="task-relation-key" label="Task key">
                      <Input
                        aria-label="Related task key"
                        placeholder="DSP-5"
                        value={relationKey}
                        onChange={(event) => {
                          setRelationKey(event.target.value);
                          setRelationError(null);
                        }}
                      />
                    </Field>
                    <Field id="task-relation-kind" label="Relation">
                      <Select
                        aria-label="Relation type"
                        value={relationKind}
                        onChange={(event) =>
                          setRelationKind(event.target.value === 'related' ? 'related' : 'blocks')
                        }
                      >
                        <option value="blocks">This task blocks</option>
                        <option value="related">Related to</option>
                      </Select>
                    </Field>
                  </div>
                  {relationError !== null ? (
                    <p className="text-small text-danger-700" role="alert">
                      {relationError}
                    </p>
                  ) : null}
                  <Button
                    type="submit"
                    size="sm"
                    variant="secondary"
                    disabled={!relationKey.trim()}
                    loading={relationResolving || createRelation.isPending}
                  >
                    <Plus size={16} aria-hidden="true" />
                    Add relation
                  </Button>
                </form>
              )}
            </Section>

            <Section title="Comments">
              {commentsQuery.isError ? (
                <p className="flex items-center gap-2 text-small text-danger-700">
                  <span>Could not load comments.</span>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => void commentsQuery.refetch()}
                  >
                    Retry
                  </Button>
                </p>
              ) : commentsQuery.isLoading ? (
                <Skeleton lines={2} />
              ) : (commentsQuery.data?.items ?? []).length === 0 ? (
                <p className="text-small text-fg-muted">No comments yet.</p>
              ) : (
                <ul className="space-y-4">
                  {(commentsQuery.data?.items ?? []).map((comment) => {
                    const authorName = comment.author.display_name;
                    const isOwn = meId !== null && comment.author_id === meId;
                    const isEditing = editingCommentId === comment.id;
                    return (
                      <li key={comment.id} className="space-y-1.5">
                        <p className="flex flex-wrap items-center gap-2 text-small">
                          <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-bg-muted text-caption font-semibold text-fg">
                            {initialsFor(authorName)}
                          </span>
                          <span className="font-medium text-fg">{authorName}</span>
                          <span className="text-fg-muted" title={comment.created_at}>
                            {formatRelativeTime(comment.created_at)}
                          </span>
                          {comment.edited_at !== null ? (
                            <span className="text-fg-muted">(edited)</span>
                          ) : null}
                        </p>
                        {isEditing ? (
                          <div className="space-y-2">
                            <RichTextEditor
                              key={
                                'edit-' +
                                String(comment.id) +
                                '-' +
                                (comment.edited_at ?? 'initial')
                              }
                              initialJson={comment.body_json}
                              variant="compact"
                              editable={true}
                              ariaLabel="Edit comment"
                              onChange={(json) => setCommentEditDraft(json)}
                            />
                            <div className="flex gap-2">
                              <Button
                                type="button"
                                size="sm"
                                loading={updateComment.isPending}
                                onClick={() => handleSaveCommentEdit(comment)}
                              >
                                Save comment
                              </Button>
                              <Button
                                type="button"
                                size="sm"
                                variant="secondary"
                                onClick={() => {
                                  setEditingCommentId(null);
                                  setCommentEditDraft(undefined);
                                }}
                              >
                                Cancel
                              </Button>
                            </div>
                          </div>
                        ) : comment.body_json !== null ? (
                          <RichTextEditor
                            key={'comment-' + String(comment.id)}
                            initialJson={comment.body_json}
                            editable={false}
                            ariaLabel={'Comment by ' + authorName}
                          />
                        ) : (
                          <p className="whitespace-pre-wrap text-base sm:text-sm text-fg">
                            {comment.body_text}
                          </p>
                        )}
                        {isOwn && !readOnly && !isEditing ? (
                          <div className="flex gap-2">
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              aria-label={'Edit comment by ' + authorName}
                              onClick={() => {
                                setEditingCommentId(comment.id);
                                setCommentEditDraft(undefined);
                              }}
                            >
                              <Pencil size={14} aria-hidden="true" />
                              Edit
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              aria-label={'Delete comment by ' + authorName}
                              onClick={() => setDeleteCommentId(comment.id)}
                            >
                              <Trash2 size={14} aria-hidden="true" />
                              Delete
                            </Button>
                          </div>
                        ) : null}
                      </li>
                    );
                  })}
                </ul>
              )}
              {readOnly ? null : (
                <div className="space-y-2">
                  <RichTextEditor
                    key={'composer-' + String(composerNonce)}
                    initialJson={null}
                    variant="compact"
                    editable={true}
                    ariaLabel="Comment body"
                    placeholder="Write a comment..."
                    onChange={(json) => setComposerDraft(json)}
                  />
                  <Button
                    type="button"
                    size="sm"
                    disabled={normalizeEditorJson(composerDraft) === null}
                    loading={createComment.isPending}
                    onClick={handlePostComment}
                  >
                    Post comment
                  </Button>
                </div>
              )}
            </Section>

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
                      {entry.verb.startsWith('attachment.')
                        ? attachmentFilenameText(entry.changes)
                        : ''}
                      <span className="text-fg-muted" title={entry.created_at}>
                        {' - ' + formatRelativeTime(entry.created_at)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Section>
          </div>
        )}
      </Slideover>

      <ConfirmDialog
        open={reloadConfirmOpen}
        title="Discard local changes?"
        description="This task changed on the server. Reloading will discard your unsaved edits and load the latest version."
        confirmLabel="Discard and reload"
        cancelLabel="Keep editing"
        variant="primary"
        onConfirm={() => {
          setReloadConfirmOpen(false);
          void doReload();
        }}
        onOpenChange={(open) => {
          if (!open) setReloadConfirmOpen(false);
        }}
      />
      <ConfirmDialog
        open={closeConfirmOpen}
        title="Discard unsaved changes?"
        description="You have unsaved edits on this task. Closing will discard them."
        confirmLabel="Discard changes"
        cancelLabel="Keep editing"
        variant="primary"
        onConfirm={() => {
          setCloseConfirmOpen(false);
          onClose();
        }}
        onOpenChange={(open) => {
          if (!open) setCloseConfirmOpen(false);
        }}
      />
      <ConfirmDialog
        open={deleteCommentId !== null}
        title="Delete this comment?"
        description="This comment will be removed from the thread."
        confirmLabel="Delete comment"
        onConfirm={() => {
          if (deleteCommentId === null) return;
          const id = deleteCommentId;
          setDeleteCommentId(null);
          deleteComment.mutate(id, {
            onError: (error) =>
              toast.error(error instanceof Error ? error.message : 'Could not delete the comment.'),
          });
        }}
        onOpenChange={(open) => {
          if (!open) setDeleteCommentId(null);
        }}
        loading={deleteComment.isPending}
      />
    </>
  );
}

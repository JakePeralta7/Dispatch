/**
 * Project status updates: composer, history and per-update discussion.
 *
 * The server owns the rules mirrored here: members+ post, the author or a
 * project admin+ edits/deletes an update, only an author edits/deletes their
 * comment, viewers read everything. The latest update drives the header
 * health chip (shown at the top of the stream for context).
 */
import {
  Badge,
  Button,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  FormField,
  SelectField,
  Skeleton,
} from '@ui';
import { Pencil, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import type { ProjectMemberRead, StatusUpdateRead } from '../../api/hooks';
import {
  type CommentRead,
  useCreateProjectStatusUpdate,
  useCreateStatusUpdateComment,
  useDeleteProjectStatusUpdate,
  useDeleteStatusUpdateComment,
  useProjectStatusUpdates,
  useStatusUpdateComments,
  useUpdateProjectStatusUpdate,
  useUpdateStatusUpdateComment,
} from '../../api/hooks';
import { formatRelativeTime } from '../../features/shared/dates';
import { initialsFor } from '../board/taskBits';
import {
  type EditorJson,
  type Mentionable,
  normalizeEditorJson,
  RichTextEditor,
} from '../RichTextEditor';
import {
  PROJECT_STATUS_META,
  PROJECT_STATUS_OPTIONS,
  ProjectHealthChip,
} from './ProjectHealthChip';

export interface StatusUpdatesProps {
  projectId: number;
  role: string | undefined;
  isArchived: boolean;
  memberItems: ProjectMemberRead[];
  meId: number | null;
  health: StatusUpdateRead['state'] | null;
}

function StatusUpdateCard({
  projectId,
  update,
  canWrite,
  isAdmin,
  meId,
  mentionables,
}: {
  projectId: number;
  update: StatusUpdateRead;
  canWrite: boolean;
  isAdmin: boolean;
  meId: number | null;
  mentionables: Mentionable[];
}) {
  const updateMutation = useUpdateProjectStatusUpdate(projectId);
  const deleteMutation = useDeleteProjectStatusUpdate(projectId);
  const comments = useStatusUpdateComments(projectId, update.id);
  const createComment = useCreateStatusUpdateComment(projectId, update.id);
  const updateComment = useUpdateStatusUpdateComment(projectId, update.id);
  const deleteComment = useDeleteStatusUpdateComment(projectId, update.id);

  const [editing, setEditing] = useState(false);
  const [editState, setEditState] = useState(update.state);
  const [editTitle, setEditTitle] = useState(update.title);
  const [editBody, setEditBody] = useState<EditorJson | null>(update.body_json ?? null);
  const [editError, setEditError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [commentDraft, setCommentDraft] = useState<EditorJson | null>(null);
  const [commentNonce, setCommentNonce] = useState(0);
  const [commentError, setCommentError] = useState<string | null>(null);
  const [editingCommentId, setEditingCommentId] = useState<number | null>(null);
  const [commentEditDraft, setCommentEditDraft] = useState<EditorJson | null>(null);
  const [commentEditError, setCommentEditError] = useState<string | null>(null);
  const [replyingToId, setReplyingToId] = useState<number | null>(null);
  const [replyDraft, setReplyDraft] = useState<EditorJson | null>(null);
  const [replyNonce, setReplyNonce] = useState(0);
  const [confirmCommentDelete, setConfirmCommentDelete] = useState<CommentRead | null>(null);

  const canModify = canWrite && (isAdmin || (meId !== null && update.author_id === meId));
  const commentItems = comments.data?.items ?? [];
  const topLevelComments = commentItems.filter((comment) => comment.parent_comment_id === null);
  const repliesByParent = new Map<number, CommentRead[]>();
  for (const comment of commentItems) {
    if (comment.parent_comment_id === null) continue;
    const bucket = repliesByParent.get(comment.parent_comment_id) ?? [];
    bucket.push(comment);
    repliesByParent.set(comment.parent_comment_id, bucket);
  }

  const startEdit = () => {
    setEditState(update.state);
    setEditTitle(update.title);
    setEditBody(update.body_json ?? null);
    setEditError(null);
    setEditing(true);
  };

  const saveEdit = () => {
    setEditError(null);
    updateMutation.mutate(
      {
        updateId: update.id,
        payload: {
          state: editState,
          title: editTitle.trim(),
          body_json: normalizeEditorJson(editBody),
          version: update.version,
        },
      },
      {
        onSuccess: () => {
          setEditing(false);
          toast.success('Status update saved');
        },
        onError: (error) => setEditError(error instanceof Error ? error.message : 'Save failed'),
      },
    );
  };

  const postComment = () => {
    const bodyJson = normalizeEditorJson(commentDraft);
    if (bodyJson === null) return;
    setCommentError(null);
    createComment.mutate(
      { body_json: bodyJson },
      {
        onSuccess: () => {
          setCommentDraft(null);
          setCommentNonce((nonce) => nonce + 1);
        },
        onError: (error) =>
          setCommentError(error instanceof Error ? error.message : 'Could not post the comment'),
      },
    );
  };

  const postReply = (parentId: number) => {
    const bodyJson = normalizeEditorJson(replyDraft);
    if (bodyJson === null) return;
    setCommentError(null);
    createComment.mutate(
      { body_json: bodyJson, parent_comment_id: parentId },
      {
        onSuccess: () => {
          setReplyingToId(null);
          setReplyDraft(null);
          setReplyNonce((nonce) => nonce + 1);
        },
        onError: (error) =>
          setCommentError(error instanceof Error ? error.message : 'Could not post the reply'),
      },
    );
  };

  const renderComment = (comment: CommentRead) => (
    <div key={comment.id} className="space-y-1">
      <p className="flex flex-wrap items-center gap-2">
        <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-bg-muted text-caption font-semibold text-fg">
          {initialsFor(comment.author.display_name)}
        </span>
        <span className="font-medium text-fg">{comment.author.display_name}</span>
        <span className="text-caption text-fg-muted" title={comment.created_at}>
          {formatRelativeTime(comment.created_at)}
        </span>
        {comment.edited_at !== null ? (
          <span className="text-caption text-fg-muted">(edited)</span>
        ) : null}
        {canWrite && meId !== null && comment.author_id === meId ? (
          <span className="ml-auto flex gap-1">
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Edit comment"
              onClick={() => {
                setEditingCommentId(comment.id);
                setCommentEditDraft(comment.body_json ?? null);
                setCommentEditError(null);
              }}
            >
              <Pencil size={12} aria-hidden="true" />
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Delete comment"
              onClick={() => setConfirmCommentDelete(comment)}
            >
              <Trash2 size={12} aria-hidden="true" />
            </Button>
          </span>
        ) : null}
      </p>
      {editingCommentId === comment.id ? (
        <div className="space-y-2">
          <RichTextEditor
            key={'comment-edit-' + String(comment.id)}
            initialJson={comment.body_json}
            variant="compact"
            ariaLabel="Edit comment"
            mentionables={mentionables}
            onChange={(json) => setCommentEditDraft(json)}
          />
          {commentEditError !== null ? (
            <p className="text-sm text-danger-700" role="alert">
              {commentEditError}
            </p>
          ) : null}
          <div className="flex gap-2">
            <Button
              type="button"
              size="sm"
              loading={updateComment.isPending}
              onClick={() =>
                updateComment.mutate(
                  {
                    commentId: comment.id,
                    payload: { body_json: normalizeEditorJson(commentEditDraft) },
                  },
                  {
                    onSuccess: () => setEditingCommentId(null),
                    onError: (error) =>
                      setCommentEditError(
                        error instanceof Error ? error.message : 'Could not save the comment',
                      ),
                  },
                )
              }
            >
              Save
            </Button>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setEditingCommentId(null)}
            >
              Cancel
            </Button>
          </div>
        </div>
      ) : comment.body_json ? (
        <RichTextEditor
          key={'comment-view-' + String(comment.id) + '-' + (comment.edited_at ?? '')}
          initialJson={comment.body_json}
          editable={false}
          variant="compact"
          ariaLabel={'Comment by ' + comment.author.display_name}
        />
      ) : (
        <p className="whitespace-pre-line text-fg">{comment.body_text}</p>
      )}
    </div>
  );

  const meta = PROJECT_STATUS_META[update.state];

  return (
    <li className="rounded-lg border border-border bg-bg-surface p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={meta.variant}>{meta.label}</Badge>
        <h3 className="text-h4 font-semibold text-fg">{update.title}</h3>
        <span className="text-caption text-fg-muted">
          {update.author.display_name} · {formatRelativeTime(update.created_at)}
          {update.edited_at !== null ? ' · edited' : ''}
        </span>
        {canModify ? (
          <span className="ml-auto flex items-center gap-1">
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Edit status update"
              onClick={startEdit}
            >
              <Pencil size={14} aria-hidden="true" />
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Delete status update"
              onClick={() => setConfirmDelete(true)}
            >
              <Trash2 size={14} aria-hidden="true" />
            </Button>
          </span>
        ) : null}
      </div>

      {editing ? (
        <div className="mt-3 space-y-3">
          <SelectField
            id={'status-update-state-' + String(update.id)}
            label="Health"
            value={editState}
            onChange={(value) =>
              setEditState(
                PROJECT_STATUS_OPTIONS.some((option) => option.value === value)
                  ? (value as StatusUpdateRead['state'])
                  : 'on_track',
              )
            }
            options={PROJECT_STATUS_OPTIONS}
          />
          <FormField
            id={'status-update-title-' + String(update.id)}
            label="Edit title"
            value={editTitle}
            onChange={setEditTitle}
          />
          <RichTextEditor
            key={'update-edit-' + String(update.id) + '-' + String(update.version)}
            initialJson={editBody}
            variant="compact"
            ariaLabel="Status update body editor"
            onChange={(json) => setEditBody(json)}
          />
          {editError !== null ? (
            <p className="text-sm text-danger-700" role="alert">
              {editError}
            </p>
          ) : null}
          <div className="flex gap-2">
            <Button
              type="button"
              size="sm"
              loading={updateMutation.isPending}
              disabled={!editTitle.trim()}
              onClick={saveEdit}
            >
              Save
            </Button>
            <Button type="button" size="sm" variant="secondary" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </div>
      ) : (
        <div className="mt-2 space-y-1">
          {update.body_json ? (
            <RichTextEditor
              key={'update-view-' + String(update.id) + '-' + String(update.version)}
              initialJson={update.body_json}
              editable={false}
              variant="compact"
              ariaLabel={'Status update: ' + update.title}
            />
          ) : update.body_text ? (
            <p className="whitespace-pre-line text-small text-fg">{update.body_text}</p>
          ) : null}
        </div>
      )}

      <div className="mt-3 space-y-2 border-t border-border pt-3">
        <h4 className="text-small font-medium text-fg">
          Discussion <span className="text-fg-muted">({update.comment_count})</span>
        </h4>
        {comments.isLoading ? <Skeleton lines={1} /> : null}
        {comments.isError ? (
          <div
            className="flex flex-wrap items-center gap-2 text-small text-danger-700"
            role="alert"
          >
            <span>Could not load the discussion.</span>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => void comments.refetch()}
            >
              Retry
            </Button>
          </div>
        ) : null}
        {topLevelComments.length > 0 ? (
          <ul className="space-y-2">
            {topLevelComments.map((comment) => (
              <li key={comment.id} className="space-y-2 text-small">
                {renderComment(comment)}
                {(repliesByParent.get(comment.id) ?? []).length > 0 ? (
                  <ul className="ml-6 space-y-2 border-l border-border pl-3">
                    {(repliesByParent.get(comment.id) ?? []).map((reply) => (
                      <li key={reply.id}>{renderComment(reply)}</li>
                    ))}
                  </ul>
                ) : null}
                {canWrite ? (
                  replyingToId === comment.id ? (
                    <div className="ml-6 space-y-2">
                      <RichTextEditor
                        key={'reply-composer-' + String(comment.id) + '-' + String(replyNonce)}
                        variant="compact"
                        placeholder={'Reply to ' + comment.author.display_name + '…'}
                        ariaLabel="Reply to comment"
                        mentionables={mentionables}
                        onChange={(json) => setReplyDraft(json)}
                      />
                      <div className="flex gap-2">
                        <Button
                          type="button"
                          size="sm"
                          loading={createComment.isPending}
                          disabled={normalizeEditorJson(replyDraft) === null}
                          onClick={() => postReply(comment.id)}
                        >
                          Reply
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          onClick={() => setReplyingToId(null)}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setReplyingToId(comment.id);
                        setReplyDraft(null);
                      }}
                    >
                      Reply
                    </Button>
                  )
                ) : null}
              </li>
            ))}
          </ul>
        ) : comments.isLoading || comments.isError ? null : (
          <p className="text-caption text-fg-muted">No comments yet.</p>
        )}
        {canWrite ? (
          <div className="space-y-2">
            <RichTextEditor
              key={'comment-composer-' + String(commentNonce)}
              variant="compact"
              placeholder="Reply, or @mention a teammate…"
              ariaLabel="Comment on status update"
              mentionables={mentionables}
              onChange={(json) => setCommentDraft(json)}
            />
            {commentError !== null ? (
              <p className="text-sm text-danger-700" role="alert">
                {commentError}
              </p>
            ) : null}
            <Button
              type="button"
              size="sm"
              loading={createComment.isPending}
              disabled={normalizeEditorJson(commentDraft) === null}
              onClick={postComment}
            >
              Comment
            </Button>
          </div>
        ) : null}
      </div>

      <ConfirmDialog
        open={confirmDelete}
        title="Delete this status update?"
        description="The update and its discussion will be removed. The project health chip falls back to the previous update."
        confirmLabel="Delete update"
        onConfirm={() => {
          setConfirmDelete(false);
          deleteMutation.mutate(update.id, {
            onError: (error) =>
              toast.error(error instanceof Error ? error.message : 'Could not delete the update'),
          });
        }}
        onOpenChange={setConfirmDelete}
      />
      <ConfirmDialog
        open={confirmCommentDelete !== null}
        title="Delete this comment?"
        confirmLabel="Delete comment"
        onConfirm={() => {
          if (confirmCommentDelete === null) return;
          const target = confirmCommentDelete;
          setConfirmCommentDelete(null);
          deleteComment.mutate(target.id, {
            onError: (error) =>
              toast.error(error instanceof Error ? error.message : 'Could not delete the comment'),
          });
        }}
        onOpenChange={(open) => {
          if (!open) setConfirmCommentDelete(null);
        }}
      />
    </li>
  );
}

export function StatusUpdates({
  projectId,
  role,
  isArchived,
  memberItems,
  meId,
  health,
}: StatusUpdatesProps) {
  const updates = useProjectStatusUpdates(projectId);
  const createUpdate = useCreateProjectStatusUpdate(projectId);
  const [state, setState] = useState<StatusUpdateRead['state']>('on_track');
  const [title, setTitle] = useState('');
  const [body, setBody] = useState<EditorJson | null>(null);
  const [nonce, setNonce] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const canWrite = role !== undefined && role !== 'viewer' && !isArchived;
  const isAdmin = role === 'admin' || role === 'owner';
  const mentionables: Mentionable[] = memberItems.map((member) => ({
    id: member.user_id,
    username: member.username,
    displayName: member.display_name,
  }));
  const items = updates.data?.items ?? [];

  const postUpdate = () => {
    setError(null);
    createUpdate.mutate(
      {
        state,
        title: title.trim(),
        body_json: normalizeEditorJson(body),
      },
      {
        onSuccess: () => {
          setTitle('');
          setBody(null);
          setState('on_track');
          setNonce((value) => value + 1);
        },
        onError: (mutationError) =>
          setError(
            mutationError instanceof Error ? mutationError.message : 'Could not post the update',
          ),
      },
    );
  };

  return (
    <section
      aria-labelledby="overview-status-heading"
      className="space-y-3 rounded-lg border border-border bg-bg-surface p-4"
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="overview-status-heading" className="text-h3 font-semibold text-fg">
          Status updates
        </h2>
        <ProjectHealthChip health={health} />
      </div>

      {canWrite ? (
        <div className="space-y-3 rounded-lg bg-bg-muted/40 p-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <SelectField
              id="status-update-composer-state"
              label="Health"
              value={state}
              onChange={(value) =>
                setState(
                  PROJECT_STATUS_OPTIONS.some((option) => option.value === value)
                    ? (value as StatusUpdateRead['state'])
                    : 'on_track',
                )
              }
              options={PROJECT_STATUS_OPTIONS}
            />
            <FormField
              id="status-update-composer-title"
              label="Title"
              value={title}
              placeholder="What changed since the last update?"
              onChange={setTitle}
            />
          </div>
          <RichTextEditor
            key={'status-composer-' + String(nonce)}
            variant="compact"
            placeholder="Details, risks, next steps…"
            ariaLabel="Status update body"
            onChange={(json) => setBody(json)}
          />
          {error !== null ? (
            <p className="text-sm text-danger-700" role="alert">
              {error}
            </p>
          ) : null}
          <Button
            type="button"
            loading={createUpdate.isPending}
            disabled={!title.trim()}
            onClick={postUpdate}
          >
            Post update
          </Button>
        </div>
      ) : null}

      {updates.isLoading ? (
        <Skeleton lines={3} />
      ) : updates.isError ? (
        <ErrorState
          error={updates.error}
          title="Unable to load status updates"
          onRetry={() => void updates.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState
          title="No status updates yet"
          description="Post the first update to give the project a health signal."
        />
      ) : (
        <ul className="space-y-3">
          {items.map((update) => (
            <StatusUpdateCard
              key={update.id}
              projectId={projectId}
              update={update}
              canWrite={canWrite}
              isAdmin={isAdmin}
              meId={meId}
              mentionables={mentionables}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

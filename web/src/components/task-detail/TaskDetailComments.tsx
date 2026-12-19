/** Comment thread, inline edit, composer and the delete confirmation. */
import { Button, ConfirmDialog, Skeleton } from '@ui';
import { Pencil, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import {
  type CommentRead,
  useCreateComment,
  useDeleteComment,
  useTaskComments,
  useUpdateComment,
} from '../../api/hooks';
import { formatRelativeTime } from '../../features/shared/dates';
import { initialsFor } from '../board/taskBits';
import { normalizeEditorJson, RichTextEditor } from '../RichTextEditor';
import { Section } from './Section';
import type { TaskDrafts } from './useTaskDrafts';

export interface TaskDetailCommentsProps {
  taskId: number;
  readOnly: boolean;
  meId: number | null;
  drafts: TaskDrafts;
}

export function TaskDetailComments({ taskId, readOnly, meId, drafts }: TaskDetailCommentsProps) {
  const commentsQuery = useTaskComments(taskId);
  const createComment = useCreateComment(taskId);
  const updateComment = useUpdateComment(taskId);
  const deleteComment = useDeleteComment(taskId);
  const [deleteCommentId, setDeleteCommentId] = useState<number | null>(null);

  const handlePostComment = () => {
    const bodyJson = normalizeEditorJson(drafts.composerDraft);
    if (bodyJson === null) return;
    createComment.mutate(bodyJson, {
      onSuccess: () => {
        drafts.setComposerDraft(null);
        drafts.bumpComposerNonce();
      },
      onError: (error) =>
        toast.error(error instanceof Error ? error.message : 'Could not post the comment.'),
    });
  };

  const handleSaveCommentEdit = (comment: CommentRead) => {
    const bodyJson =
      drafts.commentEditDraft === undefined ? comment.body_json : drafts.commentEditDraft;
    updateComment.mutate(
      { commentId: comment.id, bodyJson },
      {
        onSuccess: () => {
          drafts.setEditingCommentId(null);
          drafts.setCommentEditDraft(undefined);
        },
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not save the comment.'),
      },
    );
  };

  return (
    <>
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
              const isEditing = drafts.editingCommentId === comment.id;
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
                        key={'edit-' + String(comment.id) + '-' + (comment.edited_at ?? 'initial')}
                        initialJson={comment.body_json}
                        variant="compact"
                        editable={true}
                        ariaLabel="Edit comment"
                        onChange={(json) => drafts.setCommentEditDraft(json)}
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
                            drafts.setEditingCommentId(null);
                            drafts.setCommentEditDraft(undefined);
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
                          drafts.setEditingCommentId(comment.id);
                          drafts.setCommentEditDraft(undefined);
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
              key={'composer-' + String(drafts.composerNonce)}
              initialJson={null}
              variant="compact"
              editable={true}
              ariaLabel="Comment body"
              placeholder="Write a comment..."
              onChange={(json) => drafts.setComposerDraft(json)}
            />
            <Button
              type="button"
              size="sm"
              disabled={normalizeEditorJson(drafts.composerDraft) === null}
              loading={createComment.isPending}
              onClick={handlePostComment}
            >
              Post comment
            </Button>
          </div>
        )}
      </Section>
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

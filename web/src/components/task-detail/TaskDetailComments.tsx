/**
 * Comment thread: composer, one-level replies, @mention autocomplete,
 * emoji reactions, resolve/unresolve with a client-side filter, per-comment
 * attachments and inline edit/delete. Server rules (author-only writes,
 * member+ for new content, viewer read-only) are mirrored by hiding
 * affordances, never by trusting the client.
 */
import { Button, ConfirmDialog, Skeleton } from '@ui';
import { CheckCircle2, Paperclip, Pencil, Plus, Reply, RotateCcw, Trash2, X } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import {
  type AttachmentRead,
  type CommentRead,
  useAddCommentReaction,
  useCreateComment,
  useDeleteAttachment,
  useDeleteComment,
  useProjectMembers,
  useRemoveCommentReaction,
  useSetCommentResolved,
  useTaskAttachments,
  useTaskComments,
  useTaskDetail,
  useUpdateComment,
  useUploadAttachment,
} from '../../api/hooks';
import type { AttachmentUploader } from '../../api/upload';
import { formatRelativeTime } from '../../features/shared/dates';
import { isQueuedWrite } from '../../lib/offline/writes';
import { initialsFor } from '../board/taskBits';
import {
  type EditorJson,
  type Mentionable,
  normalizeEditorJson,
  RichTextEditor,
} from '../RichTextEditor';
import { attachmentDownloadUrl, attachmentErrorMessage, formatBytes } from '../TaskAttachments';
import { Section } from './Section';
import type { TaskDrafts } from './useTaskDrafts';

// A small palette keeps reactions one click away without a picker library.
const QUICK_EMOJIS = ['👍', '❤️', '🎉', '✅', '👀', '😄'];

type ResolvedFilter = 'all' | 'open' | 'resolved';

export interface TaskDetailCommentsProps {
  taskId: number;
  readOnly: boolean;
  meId: number | null;
  drafts: TaskDrafts;
  /** Injectable uploader seam; defaults to the XHR uploader. */
  uploader?: AttachmentUploader;
}

function ThreadFilterButton({
  value,
  current,
  onSelect,
  children,
}: {
  value: ResolvedFilter;
  current: ResolvedFilter;
  onSelect: (value: ResolvedFilter) => void;
  children: React.ReactNode;
}) {
  return (
    <Button
      type="button"
      size="sm"
      variant={value === current ? 'secondary' : 'ghost'}
      aria-pressed={value === current}
      onClick={() => onSelect(value)}
    >
      {children}
    </Button>
  );
}

export function TaskDetailComments({
  taskId,
  readOnly,
  meId,
  drafts,
  uploader,
}: TaskDetailCommentsProps) {
  // The task detail and project member list are already loaded by the shell;
  // reading them here reuses those cache entries instead of widening props.
  const detailQuery = useTaskDetail(taskId);
  const projectId = detailQuery.data?.project_id ?? null;
  const membersQuery = useProjectMembers(projectId);
  const members = membersQuery.data?.items ?? [];
  const myRole = members.find((member) => member.user_id === meId)?.role ?? null;
  const attachmentsQuery = useTaskAttachments(taskId);
  const createComment = useCreateComment(taskId);
  const updateComment = useUpdateComment(taskId);
  const deleteComment = useDeleteComment(taskId);
  const addReaction = useAddCommentReaction(taskId);
  const removeReaction = useRemoveCommentReaction(taskId);
  const setResolved = useSetCommentResolved(taskId);
  const uploadAttachment = useUploadAttachment(taskId, projectId ?? -1, uploader);
  const deleteAttachment = useDeleteAttachment(taskId, projectId ?? -1);

  const [deleteCommentTarget, setDeleteCommentTarget] = useState<CommentRead | null>(null);
  const [deleteAttachmentTarget, setDeleteAttachmentTarget] = useState<AttachmentRead | null>(null);
  const [replyingToId, setReplyingToId] = useState<number | null>(null);
  const [replyDraft, setReplyDraft] = useState<EditorJson | null>(null);
  const [replyNonce, setReplyNonce] = useState(0);
  const [reactionMenuFor, setReactionMenuFor] = useState<number | null>(null);
  const [resolvedFilter, setResolvedFilter] = useState<ResolvedFilter>('all');
  const serverResolved = resolvedFilter === 'all' ? undefined : resolvedFilter === 'resolved';
  const commentsQuery = useTaskComments(taskId, serverResolved);

  const mentionables: Mentionable[] = members.map((member) => ({
    id: member.user_id,
    username: member.username,
    displayName: member.display_name,
  }));

  const allComments = commentsQuery.data?.items ?? [];
  const attachments = attachmentsQuery.data?.items ?? [];
  const repliesByParent = new Map<number, CommentRead[]>();
  for (const comment of allComments) {
    if (comment.parent_comment_id === null) continue;
    const bucket = repliesByParent.get(comment.parent_comment_id) ?? [];
    bucket.push(comment);
    repliesByParent.set(comment.parent_comment_id, bucket);
  }
  // The server applies the resolved filter; replies of matching threads follow.
  const threads = allComments.filter((comment) => comment.parent_comment_id === null);

  const canDeleteAttachment = (attachment: AttachmentRead) =>
    meId !== null && (attachment.uploaded_by === meId || myRole === 'admin' || myRole === 'owner');

  const handlePostComment = () => {
    const bodyJson = normalizeEditorJson(drafts.composerDraft);
    if (bodyJson === null) return;
    createComment.mutate(
      { bodyJson },
      {
        onSuccess: (result) => {
          drafts.setComposerDraft(null);
          drafts.bumpComposerNonce();
          if (isQueuedWrite(result)) {
            toast.info('Comment saved offline - it will post when you reconnect.');
          }
        },
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not post the comment.'),
      },
    );
  };

  const handlePostReply = (parentId: number) => {
    const bodyJson = normalizeEditorJson(replyDraft);
    if (bodyJson === null) return;
    createComment.mutate(
      { bodyJson, parentCommentId: parentId },
      {
        onSuccess: (result) => {
          setReplyingToId(null);
          setReplyDraft(null);
          setReplyNonce((nonce) => nonce + 1);
          if (isQueuedWrite(result)) {
            toast.info('Reply saved offline - it will post when you reconnect.');
          }
        },
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not post the reply.'),
      },
    );
  };

  const handleSaveCommentEdit = (comment: CommentRead) => {
    const bodyJson =
      drafts.commentEditDraft === undefined ? comment.body_json : drafts.commentEditDraft;
    // No draft and no stored body: nothing to save (PATCHing null would clear).
    if (bodyJson === null && drafts.commentEditDraft === undefined) return;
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

  const toggleReaction = (commentId: number, emoji: string, mine: boolean) => {
    const mutation = mine ? removeReaction : addReaction;
    mutation.mutate(
      { commentId, emoji },
      {
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not update the reaction.'),
      },
    );
  };

  const renderAttachments = (comment: CommentRead) => {
    const mine = attachments.filter((attachment) => attachment.comment_id === comment.id);
    if (mine.length === 0 && readOnly) return null;
    return (
      <div className="space-y-1">
        {mine.length > 0 ? (
          <ul className="space-y-1" aria-label={'Attachments on comment ' + String(comment.id)}>
            {mine.map((attachment) => (
              <li key={attachment.id} className="flex flex-wrap items-center gap-2 text-small">
                <Paperclip size={14} aria-hidden="true" className="text-fg-muted" />
                <a
                  href={attachmentDownloadUrl(attachment.id)}
                  download={attachment.filename}
                  aria-label={'Download ' + attachment.filename}
                  className="min-w-0 truncate font-medium text-fg hover:underline"
                >
                  {attachment.filename}
                </a>
                <span className="text-fg-muted">{formatBytes(attachment.size_bytes)}</span>
                {canDeleteAttachment(attachment) ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    aria-label={'Delete attachment ' + attachment.filename}
                    onClick={() => setDeleteAttachmentTarget(attachment)}
                  >
                    <Trash2 size={14} aria-hidden="true" />
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}
        {readOnly ? null : (
          <label className="inline-flex cursor-pointer items-center gap-1 text-small text-fg-muted hover:text-fg">
            <Paperclip size={14} aria-hidden="true" />
            Attach file
            <input
              type="file"
              className="sr-only"
              aria-label={'Attach a file to comment ' + String(comment.id)}
              onChange={(event) => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = '';
                if (file === undefined) return;
                uploadAttachment.mutate(
                  { file, commentId: comment.id },
                  {
                    onError: (error) =>
                      toast.error(attachmentErrorMessage(error, 'Could not upload the file.')),
                  },
                );
              }}
            />
          </label>
        )}
      </div>
    );
  };

  const renderComment = (comment: CommentRead, isReply: boolean) => {
    const authorName = comment.author.display_name;
    const isOwn = meId !== null && comment.author_id === meId;
    const isEditing = drafts.editingCommentId === comment.id;
    return (
      <div
        key={comment.id}
        className={isReply ? 'ml-8 space-y-1.5 border-l border-border pl-3' : 'space-y-1.5'}
      >
        <p className="flex flex-wrap items-center gap-2 text-small">
          <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-bg-muted text-caption font-semibold text-fg">
            {initialsFor(authorName)}
          </span>
          <span className="font-medium text-fg">{authorName}</span>
          <span className="text-fg-muted" title={comment.created_at}>
            {formatRelativeTime(comment.created_at)}
          </span>
          {comment.edited_at !== null ? (
            <span className="text-fg-muted" title={comment.edited_at}>
              (edited)
            </span>
          ) : null}
          {!isReply && comment.resolved_at !== null ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-bg-muted px-2 py-0.5 text-caption text-fg-muted">
              <CheckCircle2 size={12} aria-hidden="true" />
              Resolved
              {comment.resolved_by !== null ? ' by ' + comment.resolved_by.display_name : ''}
            </span>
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
              mentionables={mentionables}
              onChange={(json) => drafts.setCommentEditDraft(json)}
            />
            <div className="flex gap-2">
              <Button
                type="button"
                size="sm"
                loading={updateComment.isPending}
                disabled={drafts.commentEditDraft === undefined && comment.body_json === null}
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
          <p className="whitespace-pre-wrap text-base sm:text-sm text-fg">{comment.body_text}</p>
        )}

        {comment.reactions.length > 0 || !readOnly ? (
          <div className="flex flex-wrap items-center gap-1">
            {comment.reactions.map((reaction) => (
              <button
                key={reaction.emoji}
                type="button"
                aria-pressed={reaction.reacted_by_me}
                aria-label={'Reaction ' + reaction.emoji + ' (' + String(reaction.count) + ')'}
                disabled={readOnly}
                onClick={() => toggleReaction(comment.id, reaction.emoji, reaction.reacted_by_me)}
                className={
                  'rounded-full border px-2 py-0.5 text-small ' +
                  (reaction.reacted_by_me
                    ? 'border-accent-600 bg-bg-muted text-fg'
                    : 'border-border text-fg-muted hover:text-fg')
                }
              >
                {reaction.emoji} {reaction.count}
              </button>
            ))}
            {readOnly ? null : (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                aria-label={'Add a reaction to comment ' + String(comment.id)}
                aria-expanded={reactionMenuFor === comment.id}
                onClick={() =>
                  setReactionMenuFor(reactionMenuFor === comment.id ? null : comment.id)
                }
              >
                <Plus size={14} aria-hidden="true" />
              </Button>
            )}
            {reactionMenuFor === comment.id && !readOnly ? (
              <span className="flex items-center gap-0.5">
                {QUICK_EMOJIS.map((emoji) => {
                  const mine = comment.reactions.some(
                    (reaction) => reaction.emoji === emoji && reaction.reacted_by_me,
                  );
                  return (
                    <button
                      key={emoji}
                      type="button"
                      aria-label={'React with ' + emoji}
                      aria-pressed={mine}
                      onClick={() => {
                        toggleReaction(comment.id, emoji, mine);
                        setReactionMenuFor(null);
                      }}
                      className="rounded px-1 text-base hover:bg-bg-muted focus-ring"
                    >
                      {emoji}
                    </button>
                  );
                })}
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  aria-label="Close reaction picker"
                  onClick={() => setReactionMenuFor(null)}
                >
                  <X size={12} aria-hidden="true" />
                </Button>
              </span>
            ) : null}
          </div>
        ) : null}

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
              onClick={() => setDeleteCommentTarget(comment)}
            >
              <Trash2 size={14} aria-hidden="true" />
              Delete
            </Button>
          </div>
        ) : null}
        {renderAttachments(comment)}
      </div>
    );
  };

  return (
    <>
      <Section title="Comments">
        <fieldset className="flex flex-wrap items-center gap-1">
          <legend className="sr-only">Comment filters</legend>
          <ThreadFilterButton value="all" current={resolvedFilter} onSelect={setResolvedFilter}>
            All
          </ThreadFilterButton>
          <ThreadFilterButton value="open" current={resolvedFilter} onSelect={setResolvedFilter}>
            Open
          </ThreadFilterButton>
          <ThreadFilterButton
            value="resolved"
            current={resolvedFilter}
            onSelect={setResolvedFilter}
          >
            Resolved
          </ThreadFilterButton>
        </fieldset>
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
        ) : threads.length === 0 ? (
          <p className="text-small text-fg-muted">
            {resolvedFilter === 'all' ? 'No comments yet.' : 'No comments match this filter.'}
          </p>
        ) : (
          <ul className="space-y-4">
            {threads.map((thread) => (
              <li key={thread.id} className="space-y-2">
                {renderComment(thread, false)}
                {(repliesByParent.get(thread.id) ?? []).map((reply) => renderComment(reply, true))}
                {!readOnly && thread.parent_comment_id === null ? (
                  replyingToId === thread.id ? (
                    <div className="ml-8 space-y-2">
                      <RichTextEditor
                        key={'reply-' + String(thread.id) + '-' + String(replyNonce)}
                        initialJson={null}
                        variant="compact"
                        editable={true}
                        ariaLabel="Reply body"
                        placeholder="Write a reply..."
                        mentionables={mentionables}
                        onChange={(json) => setReplyDraft(json)}
                      />
                      <div className="flex gap-2">
                        <Button
                          type="button"
                          size="sm"
                          loading={createComment.isPending}
                          disabled={normalizeEditorJson(replyDraft) === null}
                          onClick={() => handlePostReply(thread.id)}
                        >
                          Post reply
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          onClick={() => {
                            setReplyingToId(null);
                            setReplyDraft(null);
                          }}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <div className="flex gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        aria-label={'Reply to comment by ' + thread.author.display_name}
                        onClick={() => {
                          setReplyingToId(thread.id);
                          setReplyDraft(null);
                          setReplyNonce((nonce) => nonce + 1);
                        }}
                      >
                        <Reply size={14} aria-hidden="true" />
                        Reply
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        aria-label={
                          thread.resolved_at === null ? 'Resolve thread' : 'Reopen thread'
                        }
                        loading={setResolved.isPending}
                        onClick={() =>
                          setResolved.mutate(
                            { commentId: thread.id, resolved: thread.resolved_at === null },
                            {
                              onError: (error) =>
                                toast.error(
                                  error instanceof Error
                                    ? error.message
                                    : 'Could not update the thread.',
                                ),
                            },
                          )
                        }
                      >
                        {thread.resolved_at === null ? (
                          <CheckCircle2 size={14} aria-hidden="true" />
                        ) : (
                          <RotateCcw size={14} aria-hidden="true" />
                        )}
                        {thread.resolved_at === null ? 'Resolve' : 'Reopen'}
                      </Button>
                    </div>
                  )
                ) : null}
              </li>
            ))}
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
              mentionables={mentionables}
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
        open={deleteCommentTarget !== null}
        title={
          deleteCommentTarget?.parent_comment_id === null
            ? 'Delete this comment?'
            : 'Delete this reply?'
        }
        description={
          deleteCommentTarget?.parent_comment_id === null
            ? 'This comment and its replies will be removed from the thread.'
            : 'This reply will be removed from the thread.'
        }
        confirmLabel="Delete comment"
        onConfirm={() => {
          if (deleteCommentTarget === null) return;
          const id = deleteCommentTarget.id;
          setDeleteCommentTarget(null);
          deleteComment.mutate(id, {
            onError: (error) =>
              toast.error(error instanceof Error ? error.message : 'Could not delete the comment.'),
          });
        }}
        onOpenChange={(open) => {
          if (!open) setDeleteCommentTarget(null);
        }}
        loading={deleteComment.isPending}
      />
      <ConfirmDialog
        open={deleteAttachmentTarget !== null}
        title="Delete this attachment?"
        description={
          deleteAttachmentTarget === null
            ? undefined
            : '"' + deleteAttachmentTarget.filename + '" will be removed from this comment.'
        }
        confirmLabel="Delete attachment"
        onConfirm={() => {
          if (deleteAttachmentTarget === null) return;
          const target = deleteAttachmentTarget;
          setDeleteAttachmentTarget(null);
          deleteAttachment.mutate(target.id, {
            onError: (error) =>
              toast.error(attachmentErrorMessage(error, 'Could not delete the attachment.')),
          });
        }}
        onOpenChange={(open) => {
          if (!open) setDeleteAttachmentTarget(null);
        }}
        loading={deleteAttachment.isPending}
      />
    </>
  );
}

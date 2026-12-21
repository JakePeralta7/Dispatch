/** Task comment thread, replies, reactions and resolution mutations. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useOfflineQueueInstance, useOfflineQueueReadOnly } from '../../lib/offline/queueClient';
import { commentOperation, isQueuedWrite, runOrQueue } from '../../lib/offline/writes';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import { taskActivityQueryKey, taskCommentsQueryKey, taskDetailQueryKey } from '../queryKeys';
import type { CommentReactionRead, CommentRead, Items, TaskDetailRead } from '../types';
import { primeCsrf } from './common';

/**
 * Comment thread for one task, oldest first (server order). `resolved`
 * filters top-level threads server-side (replies follow their thread), so the
 * filter stays correct once comments paginate.
 */
export function useTaskComments(taskId: number | null, resolved?: boolean) {
  const suffix = resolved === undefined ? '' : '?resolved=' + String(resolved);
  return useQuery({
    queryKey: taskCommentsQueryKey(taskId ?? -1, resolved),
    queryFn: ({ signal }) =>
      apiGet<Items<CommentRead>>('/tasks/' + taskId + '/comments' + suffix, { signal }),
    enabled: taskId !== null,
  });
}

export interface CreateCommentVariables {
  bodyJson: Record<string, unknown> | null;
  /** Top-level comment id to reply under (replies are one level deep). */
  parentCommentId?: number | null;
}

/**
 * Post a comment or reply; invalidates the thread and its activity feed.
 * Offline it is queued and replayed later (the API has no idempotency key
 * for comments: a retry after an ambiguous network failure could duplicate
 * one, which the queue panel makes visible before it syncs).
 */
export function useCreateComment(taskId: number) {
  const queryClient = useQueryClient();
  const offlineQueue = useOfflineQueueInstance();
  const offlineReadOnly = useOfflineQueueReadOnly();
  return useMutation({
    mutationFn: async ({ bodyJson, parentCommentId }: CreateCommentVariables) =>
      runOrQueue<CommentRead>({
        request: async () => {
          await primeCsrf();
          return apiPost<CommentRead>(`/tasks/${taskId}/comments`, {
            body_json: bodyJson,
            ...(parentCommentId == null ? {} : { parent_comment_id: parentCommentId }),
          });
        },
        queue: () => {
          const detail = queryClient.getQueryData<TaskDetailRead>(taskDetailQueryKey(taskId));
          return commentOperation(taskId, detail?.project_id ?? null, {
            body_json: bodyJson,
            ...(parentCommentId == null ? {} : { parent_comment_id: parentCommentId }),
          });
        },
        offlineQueue,
        allowQueue: !offlineReadOnly,
      }),
    onSuccess: (result) => {
      if (isQueuedWrite(result)) return;
      void queryClient.invalidateQueries({ queryKey: taskCommentsQueryKey(taskId) });
      void queryClient.invalidateQueries({ queryKey: taskActivityQueryKey(taskId) });
    },
  });
}

/** Replace a comment body (author only, enforced server-side too). */
export function useUpdateComment(taskId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      commentId,
      bodyJson,
    }: {
      commentId: number;
      bodyJson: Record<string, unknown> | null;
    }) => {
      await primeCsrf();
      return apiPatch<CommentRead>('/comments/' + commentId, { body_json: bodyJson });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: taskCommentsQueryKey(taskId) });
      void queryClient.invalidateQueries({ queryKey: taskActivityQueryKey(taskId) });
    },
  });
}

/** Soft-delete a comment and its replies (author only, enforced server-side). */
export function useDeleteComment(taskId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (commentId: number) => {
      await primeCsrf();
      await apiDelete<void>('/comments/' + commentId);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: taskCommentsQueryKey(taskId) });
      void queryClient.invalidateQueries({ queryKey: taskActivityQueryKey(taskId) });
    },
  });
}

function useCommentMutation<TVariables>(
  taskId: number,
  mutationFn: (variables: TVariables) => Promise<unknown>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: taskCommentsQueryKey(taskId) });
      void queryClient.invalidateQueries({ queryKey: taskActivityQueryKey(taskId) });
    },
  });
}

export interface CommentReactionVariables {
  commentId: number;
  emoji: string;
}

/** Add the caller's emoji reaction (idempotent server-side). */
export function useAddCommentReaction(taskId: number) {
  return useCommentMutation(taskId, async ({ commentId, emoji }: CommentReactionVariables) => {
    await primeCsrf();
    return apiPost<CommentReactionRead>('/comments/' + commentId + '/reactions', { emoji });
  });
}

/** Remove the caller's emoji reaction (absent is still a success). */
export function useRemoveCommentReaction(taskId: number) {
  return useCommentMutation(taskId, async ({ commentId, emoji }: CommentReactionVariables) => {
    await primeCsrf();
    await apiDelete<void>('/comments/' + commentId + '/reactions/' + encodeURIComponent(emoji));
  });
}

/** Resolve or reopen a top-level thread (member+). */
export function useSetCommentResolved(taskId: number) {
  return useCommentMutation(
    taskId,
    async ({ commentId, resolved }: { commentId: number; resolved: boolean }) => {
      await primeCsrf();
      return apiPost<CommentRead>(
        '/comments/' + commentId + (resolved ? '/resolve' : '/unresolve'),
      );
    },
  );
}

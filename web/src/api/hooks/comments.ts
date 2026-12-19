/** Task comment thread and its mutations. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import { taskActivityQueryKey, taskCommentsQueryKey } from '../queryKeys';
import type { CommentRead, Items } from '../types';
import { primeCsrf } from './common';

/** Comment thread for one task, oldest first (server order). */
export function useTaskComments(taskId: number | null) {
  return useQuery({
    queryKey: taskCommentsQueryKey(taskId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<CommentRead>>('/tasks/' + taskId + '/comments', { signal }),
    enabled: taskId !== null,
  });
}

/** Post a comment on a task; invalidates the thread and its activity feed. */
export function useCreateComment(taskId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (bodyJson: Record<string, unknown> | null) => {
      await primeCsrf();
      return apiPost<CommentRead>('/tasks/' + taskId + '/comments', { body_json: bodyJson });
    },
    onSuccess: () => {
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

/** Soft-delete a comment (author only, enforced server-side too). */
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

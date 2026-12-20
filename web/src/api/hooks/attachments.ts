// --- task attachments (Task 11) ---------------------------------------------
//
// Uploads go through the injectable uploader seam (web/src/api/upload.ts):
// XHR with progress by default, a fake in tests. Mutations invalidate the
// attachment list, the task detail + activity, and the board/list/my-tasks
// queries so attachment_count stays correct everywhere it is shown.
import { type QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet } from '../client';
import { taskActivityQueryKey, taskAttachmentsQueryKey, taskCommentsQueryKey } from '../queryKeys';
import type { AttachmentRead, Items } from '../types';
import { type AttachmentUploader, xhrUploadAttachment } from '../upload';
import { primeCsrf } from './common';
import { invalidateProjectTaskQueries, invalidateTaskDetails } from './invalidation';

export interface UploadAttachmentVariables {
  file: File;
  /** Attach the file to one comment of the task instead of the task itself. */
  commentId?: number;
  onProgress?: (fraction: number) => void;
}

/** Attachment metadata for one task, oldest first (server order). */
export function useTaskAttachments(taskId: number | null) {
  return useQuery({
    queryKey: taskAttachmentsQueryKey(taskId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<AttachmentRead>>('/tasks/' + taskId + '/attachments', { signal }),
    enabled: taskId !== null,
  });
}

function invalidateAttachmentQueries(
  queryClient: QueryClient,
  taskId: number,
  projectId: number,
): void {
  void queryClient.invalidateQueries({ queryKey: taskAttachmentsQueryKey(taskId) });
  void queryClient.invalidateQueries({ queryKey: taskCommentsQueryKey(taskId) });
  void queryClient.invalidateQueries({ queryKey: taskActivityQueryKey(taskId) });
  invalidateTaskDetails(queryClient);
  invalidateProjectTaskQueries(queryClient, projectId);
}

/** Upload one file to a task (member+); progress comes from the uploader. */
export function useUploadAttachment(
  taskId: number,
  projectId: number,
  uploader?: AttachmentUploader,
) {
  const queryClient = useQueryClient();
  const upload = uploader ?? xhrUploadAttachment;
  return useMutation({
    mutationFn: async ({ file, commentId, onProgress }: UploadAttachmentVariables) => {
      await primeCsrf();
      return upload({ taskId, file, commentId, onProgress });
    },
    onSuccess: () => invalidateAttachmentQueries(queryClient, taskId, projectId),
  });
}

/** Soft-delete an attachment (uploader or project admin+, enforced server-side). */
export function useDeleteAttachment(taskId: number, projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (attachmentId: number) => {
      await primeCsrf();
      await apiDelete<void>('/attachments/' + attachmentId);
    },
    onSuccess: () => invalidateAttachmentQueries(queryClient, taskId, projectId),
  });
}

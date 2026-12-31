/** Project status hooks. */
import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import {
  boardColumnsQueryKey,
  myTasksQueryKey,
  projectStatusesQueryKey,
  projectTasksQueryKey,
  taskDetailPrefixQueryKey,
} from '../queryKeys';
import type { Items, StatusCreatePayload, StatusPatchPayload, StatusRead } from '../types';

/** Query options for one project's statuses (shared by dynamic fans). */
export function projectStatusesQueryOptions(projectId: number) {
  return queryOptions({
    queryKey: projectStatusesQueryKey(projectId),
    queryFn: ({ signal }) =>
      apiGet<Items<StatusRead>>(`/projects/${projectId}/statuses`, { signal }),
  });
}

/** Project statuses in board order (GET /projects/{id}/statuses). */
export function useProjectStatuses(projectId: number | null) {
  return useQuery({
    ...projectStatusesQueryOptions(projectId ?? -1),
    enabled: projectId !== null,
  });
}

/**
 * Invalidate every cached view that embeds status rows. Category changes also
 * rewrite tasks' completion stamps server-side (sync_category_completed_at),
 * so My Tasks and open task details must refresh too.
 */
function invalidateStatusViews(queryClient: ReturnType<typeof useQueryClient>, projectId: number) {
  void queryClient.invalidateQueries({ queryKey: projectStatusesQueryKey(projectId) });
  void queryClient.invalidateQueries({ queryKey: boardColumnsQueryKey(projectId) });
  void queryClient.invalidateQueries({ queryKey: projectTasksQueryKey(projectId) });
  void queryClient.invalidateQueries({ queryKey: myTasksQueryKey(projectId) });
  void queryClient.invalidateQueries({ queryKey: taskDetailPrefixQueryKey });
}

/** Append a status to the board (POST .../statuses; project admin+). */
export function useCreateStatus() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      projectId,
      payload,
    }: {
      projectId: number;
      payload: StatusCreatePayload;
    }) => {
      return apiPost<StatusRead>(`/projects/${projectId}/statuses`, payload);
    },
    onSuccess: (_status, { projectId }) => invalidateStatusViews(queryClient, projectId),
  });
}

/** Update a status: fields, default flag or position anchors (project admin+). */
export function useUpdateStatus() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      projectId,
      statusId,
      payload,
    }: {
      projectId: number;
      statusId: number;
      payload: StatusPatchPayload;
    }) => {
      return apiPatch<StatusRead>(`/projects/${projectId}/statuses/${statusId}`, payload);
    },
    onSuccess: (_status, { projectId }) => invalidateStatusViews(queryClient, projectId),
  });
}

/** Delete a status (DELETE .../statuses/{id}); last/default/in-use invariants apply. */
export function useDeleteStatus() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ projectId, statusId }: { projectId: number; statusId: number }) => {
      return apiDelete<void>(`/projects/${projectId}/statuses/${statusId}`);
    },
    onSuccess: (_result, { projectId }) => invalidateStatusViews(queryClient, projectId),
  });
}

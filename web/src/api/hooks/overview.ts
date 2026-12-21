/** Project overview, resource links and status updates (EAB-98). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from '../client';
import {
  projectOverviewQueryKey,
  projectStatusUpdatesQueryKey,
  statusUpdateCommentsQueryKey,
} from '../queryKeys';
import type {
  CommentCreatePayload,
  CommentRead,
  Items,
  ProjectOverviewPatchPayload,
  ProjectOverviewRead,
  ProjectResourceCreatePayload,
  ProjectResourceOrderPayload,
  ProjectResourcePatchPayload,
  ProjectResourceRead,
  StatusUpdateCreatePayload,
  StatusUpdatePatchPayload,
  StatusUpdateRead,
} from '../types';
import { primeCsrf } from './common';

/** Project overview content, resources and health chip (GET .../overview). */
export function useProjectOverview(projectId: number | null) {
  return useQuery({
    queryKey: projectOverviewQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<ProjectOverviewRead>(`/projects/${projectId}/overview`, { signal }),
    enabled: projectId !== null,
  });
}

/** Edit the brief/key facts (PATCH .../overview; optional version). */
export function useUpdateProjectOverview(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: ProjectOverviewPatchPayload) => {
      await primeCsrf();
      return apiPatch<ProjectOverviewRead>(`/projects/${projectId}/overview`, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectOverviewQueryKey(projectId) });
    },
  });
}

/** Add a resource link (POST .../overview/resources). */
export function useAddProjectResource(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: ProjectResourceCreatePayload) => {
      await primeCsrf();
      return apiPost<ProjectResourceRead>(`/projects/${projectId}/overview/resources`, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectOverviewQueryKey(projectId) });
    },
  });
}

/** Rename or re-target a resource link (PATCH .../resources/{id}). */
export function useUpdateProjectResource(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      resourceId,
      payload,
    }: {
      resourceId: number;
      payload: ProjectResourcePatchPayload;
    }) => {
      await primeCsrf();
      return apiPatch<ProjectResourceRead>(
        `/projects/${projectId}/overview/resources/${resourceId}`,
        payload,
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectOverviewQueryKey(projectId) });
    },
  });
}

/** Remove a resource link (DELETE .../resources/{id}). */
export function useDeleteProjectResource(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (resourceId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/projects/${projectId}/overview/resources/${resourceId}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectOverviewQueryKey(projectId) });
    },
  });
}

/** Rewrite the resource order (PUT .../resources/order). */
export function useReorderProjectResources(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: ProjectResourceOrderPayload) => {
      await primeCsrf();
      return apiPut<Items<ProjectResourceRead>>(
        `/projects/${projectId}/overview/resources/order`,
        payload,
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectOverviewQueryKey(projectId) });
    },
  });
}

/** Status-update history, newest first (GET .../status-updates). */
export function useProjectStatusUpdates(projectId: number | null) {
  return useQuery({
    queryKey: projectStatusUpdatesQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<StatusUpdateRead>>(`/projects/${projectId}/status-updates`, { signal }),
    enabled: projectId !== null,
  });
}

/** Post a status update (POST .../status-updates). */
export function useCreateProjectStatusUpdate(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: StatusUpdateCreatePayload) => {
      await primeCsrf();
      return apiPost<StatusUpdateRead>(`/projects/${projectId}/status-updates`, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectStatusUpdatesQueryKey(projectId) });
      void queryClient.invalidateQueries({ queryKey: projectOverviewQueryKey(projectId) });
    },
  });
}

/** Edit a status update (PATCH .../status-updates/{id}; optional version). */
export function useUpdateProjectStatusUpdate(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      updateId,
      payload,
    }: {
      updateId: number;
      payload: StatusUpdatePatchPayload;
    }) => {
      await primeCsrf();
      return apiPatch<StatusUpdateRead>(
        `/projects/${projectId}/status-updates/${updateId}`,
        payload,
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectStatusUpdatesQueryKey(projectId) });
      void queryClient.invalidateQueries({ queryKey: projectOverviewQueryKey(projectId) });
    },
  });
}

/** Delete a status update and its discussion (DELETE .../status-updates/{id}). */
export function useDeleteProjectStatusUpdate(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (updateId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/projects/${projectId}/status-updates/${updateId}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: projectStatusUpdatesQueryKey(projectId) });
      void queryClient.invalidateQueries({ queryKey: projectOverviewQueryKey(projectId) });
    },
  });
}

/** Discussion on one status update, oldest first (GET .../{id}/comments). */
export function useStatusUpdateComments(projectId: number, updateId: number) {
  return useQuery({
    queryKey: statusUpdateCommentsQueryKey(projectId, updateId),
    queryFn: ({ signal }) =>
      apiGet<Items<CommentRead>>(`/projects/${projectId}/status-updates/${updateId}/comments`, {
        signal,
      }),
  });
}

/** Comment on a status update (POST .../{id}/comments). */
export function useCreateStatusUpdateComment(projectId: number, updateId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: CommentCreatePayload) => {
      await primeCsrf();
      return apiPost<CommentRead>(
        `/projects/${projectId}/status-updates/${updateId}/comments`,
        payload,
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: statusUpdateCommentsQueryKey(projectId, updateId),
      });
      void queryClient.invalidateQueries({ queryKey: projectStatusUpdatesQueryKey(projectId) });
    },
  });
}

/** Edit one's own status-update comment (PATCH .../comments/{id}). */
export function useUpdateStatusUpdateComment(projectId: number, updateId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      commentId,
      payload,
    }: {
      commentId: number;
      payload: CommentCreatePayload;
    }) => {
      await primeCsrf();
      return apiPatch<CommentRead>(
        `/projects/${projectId}/status-updates/${updateId}/comments/${commentId}`,
        payload,
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: statusUpdateCommentsQueryKey(projectId, updateId),
      });
    },
  });
}

/** Soft-delete one's own status-update comment (DELETE .../comments/{id}). */
export function useDeleteStatusUpdateComment(projectId: number, updateId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (commentId: number) => {
      await primeCsrf();
      await apiDelete<void>(
        `/projects/${projectId}/status-updates/${updateId}/comments/${commentId}`,
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: statusUpdateCommentsQueryKey(projectId, updateId),
      });
      void queryClient.invalidateQueries({ queryKey: projectStatusUpdatesQueryKey(projectId) });
    },
  });
}

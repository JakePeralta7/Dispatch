/** Workspace CRUD hooks. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiGet, apiPatch, apiPost } from '../client';
import { myProjectsQueryKey, workspaceQueryKey, workspacesQueryKey } from '../queryKeys';
import type { Items, WorkspaceCreatePayload, WorkspacePatchPayload, WorkspaceRead } from '../types';

/** Workspaces the caller belongs to (GET /workspaces). */
export function useWorkspaces(enabled = true) {
  return useQuery({
    queryKey: workspacesQueryKey,
    queryFn: ({ signal }) => apiGet<Items<WorkspaceRead>>('/workspaces', { signal }),
    enabled,
  });
}

/** Create a workspace (POST /workspaces); the slug is derived server-side
 *  when omitted, so callers send the name only. */
export function useCreateWorkspace() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: WorkspaceCreatePayload) => {
      return apiPost<WorkspaceRead>('/workspaces', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
    },
  });
}

/** One workspace the caller can see (GET /workspaces/{id}). */
export function useWorkspace(workspaceId: number | null) {
  return useQuery({
    queryKey: workspaceQueryKey(workspaceId ?? -1),
    queryFn: ({ signal }) => apiGet<WorkspaceRead>(`/workspaces/${workspaceId}`, { signal }),
    enabled: workspaceId !== null,
  });
}

/** Rename or describe a workspace (PATCH /workspaces/{id}; admin+). */
export function useUpdateWorkspace() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      workspaceId,
      payload,
    }: {
      workspaceId: number;
      payload: WorkspacePatchPayload;
    }) => {
      return apiPatch<WorkspaceRead>(`/workspaces/${workspaceId}`, payload);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(workspaceQueryKey(updated.id), updated);
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
    },
  });
}

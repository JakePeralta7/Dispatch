/** Project CRUD hooks. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import {
  boardColumnsQueryKey,
  myProjectsQueryKey,
  projectBoardsQueryKey,
  projectMembersQueryKey,
  projectQueryKey,
  projectStatusesQueryKey,
  projectTasksQueryKey,
  workspacesQueryKey,
} from '../queryKeys';
import type { Items, ProjectCreatePayload, ProjectPatchPayload, ProjectRead } from '../types';

/** Every project the caller can see, across workspaces (GET /projects). */
export function useMyProjects(enabled = true) {
  return useQuery({
    queryKey: myProjectsQueryKey,
    queryFn: ({ signal }) => apiGet<Items<ProjectRead>>('/projects', { signal }),
    enabled,
  });
}

/** Create a project in a workspace (POST /workspaces/{id}/projects). */
export function useCreateProject() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      workspaceId,
      payload,
    }: {
      workspaceId: number;
      payload: ProjectCreatePayload;
    }) => {
      return apiPost<ProjectRead>(`/workspaces/${workspaceId}/projects`, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
    },
  });
}

/** One visible project (GET /projects/{id}). */
export function useProject(projectId: number | null) {
  return useQuery({
    queryKey: projectQueryKey(projectId ?? -1),
    queryFn: ({ signal }) => apiGet<ProjectRead>(`/projects/${projectId}`, { signal }),
    enabled: projectId !== null,
  });
}

/** Rename/describe/archive a project (PATCH /projects/{id}; effective admin+). */
export function useUpdateProject() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      projectId,
      payload,
    }: {
      projectId: number;
      payload: ProjectPatchPayload;
    }) => {
      return apiPatch<ProjectRead>(`/projects/${projectId}`, payload);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(projectQueryKey(updated.id), updated);
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
    },
  });
}

/** Archive a project (POST /projects/{id}/archive; effective admin+). */
export function useArchiveProject() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ projectId }: { projectId: number }) => {
      return apiPost<ProjectRead>(`/projects/${projectId}/archive`);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(projectQueryKey(updated.id), updated);
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
    },
  });
}

/** Soft-delete a project (DELETE /projects/{id}; owner or workspace admin+). */
export function useDeleteProject() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ projectId }: { projectId: number }) => {
      return apiDelete<void>(`/projects/${projectId}`);
    },
    onSuccess: (_result, { projectId }) => {
      queryClient.removeQueries({ queryKey: projectQueryKey(projectId) });
      queryClient.removeQueries({ queryKey: projectMembersQueryKey(projectId) });
      queryClient.removeQueries({ queryKey: projectStatusesQueryKey(projectId) });
      queryClient.removeQueries({ queryKey: projectBoardsQueryKey(projectId) });
      queryClient.removeQueries({ queryKey: boardColumnsQueryKey(projectId) });
      queryClient.removeQueries({ queryKey: projectTasksQueryKey(projectId) });
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
    },
  });
}

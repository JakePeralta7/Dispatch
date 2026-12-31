/** Workspace and project member hooks. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import { projectMembersQueryKey, workspaceMembersQueryKey } from '../queryKeys';
import type {
  Items,
  ProjectMemberCreatePayload,
  ProjectMemberPatchPayload,
  ProjectMemberRead,
  WorkspaceMemberCreatePayload,
  WorkspaceMemberPatchPayload,
  WorkspaceMemberRead,
} from '../types';

/** Project members (assignee options and header avatars). */
export function useProjectMembers(projectId: number | null) {
  return useQuery({
    queryKey: projectMembersQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<ProjectMemberRead>>(`/projects/${projectId}/members`, { signal }),
    enabled: projectId !== null,
  });
}

/** Members of one workspace with their roles (GET /workspaces/{id}/members). */
export function useWorkspaceMembers(workspaceId: number | null, enabled = true) {
  return useQuery({
    queryKey: workspaceMembersQueryKey(workspaceId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<WorkspaceMemberRead>>(`/workspaces/${workspaceId}/members`, { signal }),
    enabled: workspaceId !== null && enabled,
  });
}

/** Add an existing user to a workspace (POST .../members; admin+). */
export function useAddWorkspaceMember() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      workspaceId,
      payload,
    }: {
      workspaceId: number;
      payload: WorkspaceMemberCreatePayload;
    }) => {
      return apiPost<WorkspaceMemberRead>(`/workspaces/${workspaceId}/members`, payload);
    },
    onSuccess: (_member, { workspaceId }) => {
      void queryClient.invalidateQueries({ queryKey: workspaceMembersQueryKey(workspaceId) });
    },
  });
}

/** Change a workspace member's role (PATCH .../members/{userId}; admin+). */
export function useUpdateWorkspaceMember() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      workspaceId,
      userId,
      payload,
    }: {
      workspaceId: number;
      userId: number;
      payload: WorkspaceMemberPatchPayload;
    }) => {
      return apiPatch<WorkspaceMemberRead>(`/workspaces/${workspaceId}/members/${userId}`, payload);
    },
    onSuccess: (_member, { workspaceId }) => {
      void queryClient.invalidateQueries({ queryKey: workspaceMembersQueryKey(workspaceId) });
    },
  });
}

/** Remove a workspace member (DELETE .../members/{userId}; admin+). */
export function useRemoveWorkspaceMember() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ workspaceId, userId }: { workspaceId: number; userId: number }) => {
      return apiDelete<void>(`/workspaces/${workspaceId}/members/${userId}`);
    },
    onSuccess: (_result, { workspaceId }) => {
      void queryClient.invalidateQueries({ queryKey: workspaceMembersQueryKey(workspaceId) });
    },
  });
}

/** Add a workspace member to the project (POST .../members; project admin+). */
export function useAddProjectMember() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      projectId,
      payload,
    }: {
      projectId: number;
      payload: ProjectMemberCreatePayload;
    }) => {
      return apiPost<ProjectMemberRead>(`/projects/${projectId}/members`, payload);
    },
    onSuccess: (_member, { projectId }) => {
      void queryClient.invalidateQueries({ queryKey: projectMembersQueryKey(projectId) });
    },
  });
}

/** Change a project member's role (PATCH .../members/{userId}; project admin+). */
export function useUpdateProjectMember() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      projectId,
      userId,
      payload,
    }: {
      projectId: number;
      userId: number;
      payload: ProjectMemberPatchPayload;
    }) => {
      return apiPatch<ProjectMemberRead>(`/projects/${projectId}/members/${userId}`, payload);
    },
    onSuccess: (_member, { projectId }) => {
      void queryClient.invalidateQueries({ queryKey: projectMembersQueryKey(projectId) });
    },
  });
}

/** Remove a project member (DELETE .../members/{userId}; project admin+). */
export function useRemoveProjectMember() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ projectId, userId }: { projectId: number; userId: number }) => {
      return apiDelete<void>(`/projects/${projectId}/members/${userId}`);
    },
    onSuccess: (_result, { projectId }) => {
      void queryClient.invalidateQueries({ queryKey: projectMembersQueryKey(projectId) });
    },
  });
}

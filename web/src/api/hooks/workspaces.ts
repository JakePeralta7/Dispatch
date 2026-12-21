/** Workspaces, projects, boards, statuses and project/workspace members. */
import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { BoardColumns } from '../../features/board/board';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import {
  boardColumnsQueryKey,
  myProjectsQueryKey,
  myTasksQueryKey,
  projectBoardsQueryKey,
  projectMembersQueryKey,
  projectQueryKey,
  projectStatusesQueryKey,
  projectTasksQueryKey,
  taskDetailPrefixQueryKey,
  workspaceMembersQueryKey,
  workspaceQueryKey,
  workspacesQueryKey,
} from '../queryKeys';
import type {
  BoardCreatePayload,
  BoardPatchPayload,
  BoardRead,
  Items,
  ProjectCreatePayload,
  ProjectMemberCreatePayload,
  ProjectMemberPatchPayload,
  ProjectMemberRead,
  ProjectPatchPayload,
  ProjectRead,
  StatusCreatePayload,
  StatusPatchPayload,
  StatusRead,
  WorkspaceCreatePayload,
  WorkspaceMemberCreatePayload,
  WorkspaceMemberPatchPayload,
  WorkspaceMemberRead,
  WorkspacePatchPayload,
  WorkspaceRead,
} from '../types';
import { primeCsrf } from './common';

/** Every project the caller can see, across workspaces (GET /projects). */
export function useMyProjects(enabled = true) {
  return useQuery({
    queryKey: myProjectsQueryKey,
    queryFn: ({ signal }) => apiGet<Items<ProjectRead>>('/projects', { signal }),
    enabled,
  });
}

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
      await primeCsrf();
      return apiPost<WorkspaceRead>('/workspaces', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
    },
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
      await primeCsrf();
      return apiPost<ProjectRead>('/workspaces/' + workspaceId + '/projects', payload);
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

/** A project's boards in API order (default first). */
export function useProjectBoards(projectId: number | null) {
  return useQuery({
    queryKey: projectBoardsQueryKey(projectId ?? -1),
    queryFn: ({ signal }) => apiGet<Items<BoardRead>>(`/projects/${projectId}/boards`, { signal }),
    enabled: projectId !== null,
  });
}

/** Board columns payload: ordered statuses, top-level tasks, counts. */
export function useBoardColumns(projectId: number | null, boardId: number | null) {
  return useQuery({
    queryKey: boardColumnsQueryKey(projectId ?? -1, boardId),
    queryFn: ({ signal }) =>
      apiGet<BoardColumns>(`/projects/${projectId}/boards/${boardId}/columns`, {
        signal,
      }),
    enabled: projectId !== null && boardId !== null,
  });
}

/** Project members (assignee options and header avatars). */
export function useProjectMembers(projectId: number | null) {
  return useQuery({
    queryKey: projectMembersQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<ProjectMemberRead>>(`/projects/${projectId}/members`, { signal }),
    enabled: projectId !== null,
  });
}

// --- workspace administration (E01) -----------------------------------------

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
      await primeCsrf();
      return apiPatch<WorkspaceRead>(`/workspaces/${workspaceId}`, payload);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(workspaceQueryKey(updated.id), updated);
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
    },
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
      await primeCsrf();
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
      await primeCsrf();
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
      await primeCsrf();
      return apiDelete<void>(`/workspaces/${workspaceId}/members/${userId}`);
    },
    onSuccess: (_result, { workspaceId }) => {
      void queryClient.invalidateQueries({ queryKey: workspaceMembersQueryKey(workspaceId) });
    },
  });
}

// --- project administration (E01) -------------------------------------------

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
      await primeCsrf();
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
      await primeCsrf();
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
      await primeCsrf();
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
      await primeCsrf();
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
      await primeCsrf();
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
      await primeCsrf();
      return apiDelete<void>(`/projects/${projectId}/members/${userId}`);
    },
    onSuccess: (_result, { projectId }) => {
      void queryClient.invalidateQueries({ queryKey: projectMembersQueryKey(projectId) });
    },
  });
}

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
      await primeCsrf();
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
      await primeCsrf();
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
      await primeCsrf();
      return apiDelete<void>(`/projects/${projectId}/statuses/${statusId}`);
    },
    onSuccess: (_result, { projectId }) => invalidateStatusViews(queryClient, projectId),
  });
}

// --- board administration (E01) ---------------------------------------------

/** Invalidate the board list and every board-columns payload for a project. */
function invalidateBoardViews(queryClient: ReturnType<typeof useQueryClient>, projectId: number) {
  void queryClient.invalidateQueries({ queryKey: projectBoardsQueryKey(projectId) });
  void queryClient.invalidateQueries({ queryKey: boardColumnsQueryKey(projectId) });
}

/** Create a board (POST .../boards; project admin+); the first board is default. */
export function useCreateBoard() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      projectId,
      payload,
    }: {
      projectId: number;
      payload: BoardCreatePayload;
    }) => {
      await primeCsrf();
      return apiPost<BoardRead>(`/projects/${projectId}/boards`, payload);
    },
    onSuccess: (_board, { projectId }) => invalidateBoardViews(queryClient, projectId),
  });
}

/** Rename a board or change the project default (PATCH .../boards/{id}; admin+). */
export function useUpdateBoard() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      projectId,
      boardId,
      payload,
    }: {
      projectId: number;
      boardId: number;
      payload: BoardPatchPayload;
    }) => {
      await primeCsrf();
      return apiPatch<BoardRead>(`/projects/${projectId}/boards/${boardId}`, payload);
    },
    onSuccess: (_board, { projectId }) => invalidateBoardViews(queryClient, projectId),
  });
}

/** Delete a board (DELETE .../boards/{id}); last/default/in-use invariants apply. */
export function useDeleteBoard() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ projectId, boardId }: { projectId: number; boardId: number }) => {
      await primeCsrf();
      return apiDelete<void>(`/projects/${projectId}/boards/${boardId}`);
    },
    onSuccess: (_result, { projectId }) => invalidateBoardViews(queryClient, projectId),
  });
}

/** Workspaces, projects, boards and project members. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { BoardColumns } from '../../features/board/board';
import { apiGet, apiPost } from '../client';
import {
  boardColumnsQueryKey,
  myProjectsQueryKey,
  projectBoardsQueryKey,
  projectMembersQueryKey,
  projectQueryKey,
  workspacesQueryKey,
} from '../queryKeys';
import type {
  BoardRead,
  Items,
  ProjectCreatePayload,
  ProjectMemberRead,
  ProjectRead,
  WorkspaceCreatePayload,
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

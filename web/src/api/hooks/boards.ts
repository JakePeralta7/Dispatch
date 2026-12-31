/** Board hooks (project boards and board-columns view). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { BoardColumns } from '../../features/board/board';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import { boardColumnsQueryKey, projectBoardsQueryKey } from '../queryKeys';
import type { BoardCreatePayload, BoardPatchPayload, BoardRead, Items } from '../types';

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
      return apiDelete<void>(`/projects/${projectId}/boards/${boardId}`);
    },
    onSuccess: (_result, { projectId }) => invalidateBoardViews(queryClient, projectId),
  });
}

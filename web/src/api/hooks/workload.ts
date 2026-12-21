/** Workload & capacity planning: reports, settings, capacities and reassign. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPut } from '../client';
import {
  dashboardDataPrefixQueryKey,
  projectDashboardPrefixQueryKey,
  projectTasksQueryKey,
  projectWorkloadQueryKey,
  taskDetailQueryKey,
  workloadCapacitiesQueryKey,
  workloadPrefixQueryKey,
  workloadSettingsQueryKey,
  workspaceWorkloadQueryKey,
} from '../queryKeys';
import type {
  Items,
  TaskRead,
  WorkloadCapacityPutPayload,
  WorkloadCapacityRead,
  WorkloadRead,
  WorkloadSettingPatchPayload,
  WorkloadSettingRead,
} from '../types';
import { primeCsrf } from './common';

/** Full workload report for a workspace (GET /workspaces/{id}/workload). */
export function useWorkspaceWorkload(workspaceId: number | null, query = '') {
  return useQuery({
    queryKey: workspaceWorkloadQueryKey(workspaceId ?? -1, query),
    queryFn: ({ signal }) =>
      apiGet<WorkloadRead>(
        `/workspaces/${workspaceId}/workload${query === '' ? '' : `?${query}`}`,
        { signal },
      ),
    enabled: workspaceId !== null,
  });
}

/** Full workload report for one project (GET /projects/{id}/workload). */
export function useProjectWorkload(projectId: number | null, query = '') {
  return useQuery({
    queryKey: projectWorkloadQueryKey(projectId ?? -1, query),
    queryFn: ({ signal }) =>
      apiGet<WorkloadRead>(`/projects/${projectId}/workload${query === '' ? '' : `?${query}`}`, {
        signal,
      }),
    enabled: projectId !== null,
  });
}

/** Workspace workload settings (GET .../workload/settings). */
export function useWorkloadSettings(workspaceId: number | null) {
  return useQuery({
    queryKey: workloadSettingsQueryKey(workspaceId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<WorkloadSettingRead>(`/workspaces/${workspaceId}/workload/settings`, { signal }),
    enabled: workspaceId !== null,
  });
}

/** Workspace member effective capacities (GET .../workload/capacities). */
export function useWorkloadCapacities(workspaceId: number | null) {
  return useQuery({
    queryKey: workloadCapacitiesQueryKey(workspaceId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<WorkloadCapacityRead>>(`/workspaces/${workspaceId}/workload/capacities`, {
        signal,
      }),
    enabled: workspaceId !== null,
  });
}

function invalidateWorkload(queryClient: ReturnType<typeof useQueryClient>, workspaceId: number) {
  void queryClient.invalidateQueries({ queryKey: workloadPrefixQueryKey });
  void queryClient.invalidateQueries({ queryKey: workloadSettingsQueryKey(workspaceId) });
  void queryClient.invalidateQueries({ queryKey: workloadCapacitiesQueryKey(workspaceId) });
  // Dashboard workload widgets read the same capacity source; without this
  // they keep their old capacity/over flag until refetched on their own.
  void queryClient.invalidateQueries({ queryKey: dashboardDataPrefixQueryKey });
  void queryClient.invalidateQueries({ queryKey: projectDashboardPrefixQueryKey });
}

/** PATCH workload settings; a stale version is a 409. */
export function useUpdateWorkloadSettings(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: WorkloadSettingPatchPayload) => {
      await primeCsrf();
      return apiPatch<WorkloadSettingRead>(`/workspaces/${workspaceId}/workload/settings`, payload);
    },
    onSuccess: () => invalidateWorkload(queryClient, workspaceId),
  });
}

/** PUT one user's weekly capacity override (optional expected version). */
export function useSetWorkloadCapacity(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      userId,
      payload,
    }: {
      userId: number;
      payload: WorkloadCapacityPutPayload;
    }) => {
      await primeCsrf();
      return apiPut<WorkloadCapacityRead>(
        `/workspaces/${workspaceId}/workload/capacities/${userId}`,
        payload,
      );
    },
    onSuccess: () => invalidateWorkload(queryClient, workspaceId),
  });
}

/** DELETE a user's capacity override (back to workspace default). */
export function useClearWorkloadCapacity(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ userId, version }: { userId: number; version?: number | null }) => {
      await primeCsrf();
      const suffix = version == null ? '' : `?version=${version}`;
      await apiDelete<void>(`/workspaces/${workspaceId}/workload/capacities/${userId}${suffix}`);
    },
    onSuccess: () => invalidateWorkload(queryClient, workspaceId),
  });
}

export interface ReassignWorkloadTaskVariables {
  taskId: number;
  projectId: number;
  userId: number;
  version: number;
}

/**
 * Drag/keyboard reassign from the workload view: replaces the task's assignee
 * set with the target user through the existing version-checked task PATCH.
 */
export function useReassignWorkloadTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, userId, version }: ReassignWorkloadTaskVariables) => {
      await primeCsrf();
      return apiPatch<TaskRead>(`/tasks/${taskId}`, {
        assignees: [userId],
        version,
      });
    },
    onSuccess: (_result, variables) => {
      void queryClient.invalidateQueries({ queryKey: workloadPrefixQueryKey });
      void queryClient.invalidateQueries({
        queryKey: projectTasksQueryKey(variables.projectId),
      });
      void queryClient.invalidateQueries({ queryKey: taskDetailQueryKey(variables.taskId) });
    },
  });
}

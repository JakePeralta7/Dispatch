/** Goals/OKRs and portfolios: rollups, links, strategy map and mutations. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from '../client';
import {
  dashboardDataPrefixQueryKey,
  goalDetailPrefixQueryKey,
  goalQueryKey,
  goalsPrefixQueryKey,
  goalsQueryKey,
  goalTaskOptionsQueryKey,
  portfolioDetailPrefixQueryKey,
  portfolioQueryKey,
  portfoliosPrefixQueryKey,
  portfoliosQueryKey,
  strategyMapPrefixQueryKey,
  strategyMapQueryKey,
} from '../queryKeys';
import type {
  GoalCreatePayload,
  GoalKind,
  GoalPatchPayload,
  GoalRead,
  GoalStatus,
  GoalSummaryRead,
  Items,
  PortfolioCreatePayload,
  PortfolioDetailRead,
  PortfolioPatchPayload,
  PortfolioRead,
  StrategyMapRead,
  TaskRead,
} from '../types';
import { primeCsrf } from './common';

export interface GoalFilters {
  kind?: GoalKind | '';
  status?: GoalStatus | '';
  owner_id?: number | null;
  parent_goal_id?: number | null;
}

function goalFilterQuery(filters: GoalFilters): string {
  const params = new URLSearchParams();
  if (filters.kind) params.set('kind', filters.kind);
  if (filters.status) params.set('status', filters.status);
  if (filters.owner_id) params.set('owner_id', String(filters.owner_id));
  if (filters.parent_goal_id) params.set('parent_goal_id', String(filters.parent_goal_id));
  return params.toString();
}

/** Goals of a workspace (GET /workspaces/{id}/goals). */
export function useGoals(workspaceId: number | null, filters: GoalFilters = {}, enabled = true) {
  return useQuery({
    queryKey: goalsQueryKey(workspaceId ?? -1, goalFilterQuery(filters)),
    queryFn: ({ signal }) => {
      const query = goalFilterQuery(filters);
      const suffix = query === '' ? '' : `?${query}`;
      return apiGet<Items<GoalSummaryRead>>(`/workspaces/${workspaceId}/goals${suffix}`, {
        signal,
      });
    },
    enabled: workspaceId !== null && enabled,
  });
}

/** Task options for the goal task linker (includes subtasks; first 500 tasks). */
export function useProjectTasksForLink(projectId: number | null) {
  return useQuery({
    queryKey: goalTaskOptionsQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<TaskRead>>(`/projects/${projectId}/tasks?limit=500`, { signal }),
    enabled: projectId !== null,
  });
}

/** One goal with visible linked projects/tasks (GET /goals/{id}). */
export function useGoal(goalId: number | null) {
  return useQuery({
    queryKey: goalQueryKey(goalId ?? -1),
    queryFn: ({ signal }) => apiGet<GoalRead>(`/goals/${goalId}`, { signal }),
    enabled: goalId !== null,
  });
}

/** Strategy map: goal summaries + portfolio health (GET /workspaces/{id}/strategy-map). */
export function useStrategyMap(workspaceId: number | null) {
  return useQuery({
    queryKey: strategyMapQueryKey(workspaceId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<StrategyMapRead>(`/workspaces/${workspaceId}/strategy-map`, { signal }),
    enabled: workspaceId !== null,
  });
}

function useInvalidateGoals(goalId?: number) {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: goalsPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: strategyMapPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: dashboardDataPrefixQueryKey });
    if (goalId !== undefined) {
      void queryClient.invalidateQueries({ queryKey: goalQueryKey(goalId) });
    }
  };
}

export function useCreateGoal(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: GoalCreatePayload) => {
      await primeCsrf();
      return apiPost<GoalRead>(`/workspaces/${workspaceId}/goals`, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: goalsPrefixQueryKey });
      void queryClient.invalidateQueries({ queryKey: strategyMapPrefixQueryKey });
      void queryClient.invalidateQueries({ queryKey: dashboardDataPrefixQueryKey });
    },
  });
}

export function useUpdateGoal(goalId: number) {
  const invalidate = useInvalidateGoals(goalId);
  return useMutation({
    mutationFn: async (payload: GoalPatchPayload) => {
      await primeCsrf();
      return apiPatch<GoalRead>(`/goals/${goalId}`, payload);
    },
    onSuccess: invalidate,
  });
}

export function useDeleteGoal() {
  const queryClient = useQueryClient();
  const invalidate = useInvalidateGoals();
  return useMutation({
    mutationFn: async (goalId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/goals/${goalId}`);
    },
    onSuccess: () => {
      invalidate();
      void queryClient.invalidateQueries({ queryKey: goalDetailPrefixQueryKey });
    },
  });
}

export function useLinkGoalProject(goalId: number) {
  const invalidate = useInvalidateGoals(goalId);
  return useMutation({
    mutationFn: async (projectId: number) => {
      await primeCsrf();
      return apiPut<GoalRead>(`/goals/${goalId}/projects/${projectId}`);
    },
    onSuccess: invalidate,
  });
}

export function useUnlinkGoalProject(goalId: number) {
  const invalidate = useInvalidateGoals(goalId);
  return useMutation({
    mutationFn: async (projectId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/goals/${goalId}/projects/${projectId}`);
    },
    onSuccess: invalidate,
  });
}

export function useLinkGoalTask(goalId: number) {
  const invalidate = useInvalidateGoals(goalId);
  return useMutation({
    mutationFn: async (taskId: number) => {
      await primeCsrf();
      return apiPut<GoalRead>(`/goals/${goalId}/tasks/${taskId}`);
    },
    onSuccess: invalidate,
  });
}

export function useUnlinkGoalTask(goalId: number) {
  const invalidate = useInvalidateGoals(goalId);
  return useMutation({
    mutationFn: async (taskId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/goals/${goalId}/tasks/${taskId}`);
    },
    onSuccess: invalidate,
  });
}

// --- portfolios ---------------------------------------------------------------

export function usePortfolios(workspaceId: number | null, enabled = true) {
  return useQuery({
    queryKey: portfoliosQueryKey(workspaceId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<PortfolioRead>>(`/workspaces/${workspaceId}/portfolios`, { signal }),
    enabled: workspaceId !== null && enabled,
  });
}

export function usePortfolio(portfolioId: number | null) {
  return useQuery({
    queryKey: portfolioQueryKey(portfolioId ?? -1),
    queryFn: ({ signal }) => apiGet<PortfolioDetailRead>(`/portfolios/${portfolioId}`, { signal }),
    enabled: portfolioId !== null,
  });
}

function useInvalidatePortfolios(portfolioId?: number) {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: portfoliosPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: strategyMapPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: dashboardDataPrefixQueryKey });
    if (portfolioId !== undefined) {
      void queryClient.invalidateQueries({ queryKey: portfolioQueryKey(portfolioId) });
    }
  };
}

export function useCreatePortfolio(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: PortfolioCreatePayload) => {
      await primeCsrf();
      return apiPost<PortfolioDetailRead>(`/workspaces/${workspaceId}/portfolios`, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: portfoliosPrefixQueryKey });
      void queryClient.invalidateQueries({ queryKey: strategyMapPrefixQueryKey });
      void queryClient.invalidateQueries({ queryKey: dashboardDataPrefixQueryKey });
    },
  });
}

export function useUpdatePortfolio(portfolioId: number) {
  const invalidate = useInvalidatePortfolios(portfolioId);
  return useMutation({
    mutationFn: async (payload: PortfolioPatchPayload) => {
      await primeCsrf();
      return apiPatch<PortfolioDetailRead>(`/portfolios/${portfolioId}`, payload);
    },
    onSuccess: invalidate,
  });
}

export function useDeletePortfolio() {
  const queryClient = useQueryClient();
  const invalidate = useInvalidatePortfolios();
  return useMutation({
    mutationFn: async (portfolioId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/portfolios/${portfolioId}`);
    },
    onSuccess: () => {
      invalidate();
      void queryClient.invalidateQueries({ queryKey: portfolioDetailPrefixQueryKey });
    },
  });
}

export function useLinkPortfolioProject(portfolioId: number) {
  const invalidate = useInvalidatePortfolios(portfolioId);
  return useMutation({
    mutationFn: async (projectId: number) => {
      await primeCsrf();
      return apiPut<PortfolioDetailRead>(`/portfolios/${portfolioId}/projects/${projectId}`);
    },
    onSuccess: invalidate,
  });
}

export function useUnlinkPortfolioProject(portfolioId: number) {
  const invalidate = useInvalidatePortfolios(portfolioId);
  return useMutation({
    mutationFn: async (projectId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/portfolios/${portfolioId}/projects/${projectId}`);
    },
    onSuccess: invalidate,
  });
}

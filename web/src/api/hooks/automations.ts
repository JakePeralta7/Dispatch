/** Automation rules, dry runs and the run log (EAB-91). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import {
  automationCatalogQueryKey,
  automationRulesQueryKey,
  automationRunsPrefixQueryKey,
  automationRunsQueryKey,
} from '../queryKeys';
import type {
  AutomationCatalogRead,
  AutomationDryRunRead,
  AutomationDryRunRequest,
  AutomationRuleCreatePayload,
  AutomationRulePatchPayload,
  AutomationRuleRead,
  AutomationRunRead,
  Items,
} from '../types';
import { primeCsrf } from './common';

export type {
  AutomationAction,
  AutomationActionPreview,
  AutomationCatalogRead,
  AutomationCondition,
  AutomationConditionResult,
  AutomationConditions,
  AutomationDryRunRead,
  AutomationDryRunRequest,
  AutomationRuleCreatePayload,
  AutomationRulePatchPayload,
  AutomationRuleRead,
  AutomationRunRead,
  AutomationTriggerConfig,
} from '../types';

const projectRulesPath = (projectId: number) => '/projects/' + projectId + '/automation-rules';
const rulePath = (projectId: number, ruleId: number) => projectRulesPath(projectId) + '/' + ruleId;
const ruleRunsPath = (ruleId: number) => '/automation-rules/' + ruleId + '/runs';

/** Static trigger/field/operator/action vocabulary for the builder. */
export function useAutomationCatalog() {
  return useQuery({
    queryKey: automationCatalogQueryKey,
    queryFn: ({ signal }) => apiGet<AutomationCatalogRead>('/automation-catalog', { signal }),
    staleTime: Number.POSITIVE_INFINITY,
  });
}

/** Project rules plus the workspace-wide rules that apply to it (admin+). */
export function useAutomationRules(projectId: number | null, enabled = true) {
  return useQuery({
    queryKey: automationRulesQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<AutomationRuleRead>>(projectRulesPath(projectId ?? -1), { signal }),
    enabled: projectId !== null && enabled,
  });
}

export function useCreateAutomationRule(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: AutomationRuleCreatePayload) => {
      await primeCsrf();
      return apiPost<AutomationRuleRead>(projectRulesPath(projectId), payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: automationRulesQueryKey(projectId) });
    },
  });
}

export function useUpdateAutomationRule(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      ruleId,
      payload,
    }: {
      ruleId: number;
      payload: AutomationRulePatchPayload;
    }) => {
      await primeCsrf();
      return apiPatch<AutomationRuleRead>(rulePath(projectId, ruleId), payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: automationRulesQueryKey(projectId) });
    },
  });
}

export function useDeleteAutomationRule(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ ruleId, version }: { ruleId: number; version: number }) => {
      await primeCsrf();
      await apiDelete<void>(rulePath(projectId, ruleId) + '?version=' + version);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: automationRulesQueryKey(projectId) });
    },
  });
}

export function useDuplicateAutomationRule(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (ruleId: number) => {
      await primeCsrf();
      return apiPost<AutomationRuleRead>(rulePath(projectId, ruleId) + '/duplicate');
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: automationRulesQueryKey(projectId) });
    },
  });
}

/** Newest-first run log for one rule with an optional status filter. */
export function useAutomationRuns(
  ruleId: number | null,
  {
    status = '',
    page = 0,
    limit = 25,
    enabled = true,
  }: { status?: string; page?: number; limit?: number; enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: automationRunsQueryKey(ruleId ?? -1, status, page),
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({ limit: String(limit), offset: String(page * limit) });
      if (status) params.set('status', status);
      return apiGet<Items<AutomationRunRead>>(
        ruleRunsPath(ruleId ?? -1) + '?' + params.toString(),
        { signal },
      );
    },
    enabled: ruleId !== null && enabled,
    // Pending runs advance without user action; poll only while in flight.
    refetchInterval: (query) =>
      query.state.data?.items.some((item) => item.status === 'pending' || item.status === 'running')
        ? 5000
        : false,
  });
}

/** Simulate a rule against a task: condition score plus validated actions. */
export function useDryRunAutomationRule(ruleId: number) {
  return useMutation({
    mutationFn: async (payload: AutomationDryRunRequest) => {
      await primeCsrf();
      return apiPost<AutomationDryRunRead>('/automation-rules/' + ruleId + '/dry-run', payload);
    },
  });
}

/** Queue a manual run, optionally against one task. */
export function useRunAutomationRule(ruleId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (taskId: number | null) => {
      await primeCsrf();
      const suffix = taskId === null ? '' : '?task_id=' + taskId;
      return apiPost<AutomationRunRead>('/automation-rules/' + ruleId + '/run' + suffix);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: automationRunsPrefixQueryKey(ruleId) });
    },
  });
}

/** Requeue a finished run as a new attempt. */
export function useRetryAutomationRun(ruleId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (runId: number) => {
      await primeCsrf();
      return apiPost<AutomationRunRead>(
        '/automation-rules/' + ruleId + '/runs/' + runId + '/retry',
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: automationRunsPrefixQueryKey(ruleId) });
    },
  });
}

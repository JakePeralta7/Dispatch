/** Workspace custom-field library and per-project field enablement. */
import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import {
  projectCustomFieldsPrefixQueryKey,
  projectCustomFieldsQueryKey,
  workspaceCustomFieldsPrefixQueryKey,
  workspaceCustomFieldsQueryKey,
} from '../queryKeys';
import type {
  CustomFieldCreatePayload,
  CustomFieldPatchPayload,
  CustomFieldRead,
  Items,
  ProjectCustomFieldCreatePayload,
  ProjectCustomFieldPatchPayload,
  ProjectCustomFieldRead,
} from '../types';
import { primeCsrf } from './common';
import { invalidateProjectTaskQueries, invalidateTaskDetails } from './invalidation';

/**
 * One workspace's custom-field library (GET /workspaces/{id}/custom-fields).
 * Archived definitions are opt-in: consumers that only offer fields to
 * enable ask for the active list, the management dialog asks for both.
 */
export function useWorkspaceCustomFields(workspaceId: number | null, includeArchived = false) {
  return useQuery({
    queryKey: workspaceCustomFieldsQueryKey(workspaceId ?? -1, includeArchived),
    queryFn: ({ signal }) =>
      apiGet<Items<CustomFieldRead>>(
        `/workspaces/${workspaceId}/custom-fields?include_archived=${includeArchived}`,
        { signal },
      ),
    enabled: workspaceId !== null,
  });
}

/** Query options for one project's enabled fields (shared by dynamic fans). */
export function projectCustomFieldsQueryOptions(projectId: number) {
  return queryOptions({
    queryKey: projectCustomFieldsQueryKey(projectId),
    queryFn: ({ signal }) =>
      apiGet<Items<ProjectCustomFieldRead>>(`/projects/${projectId}/custom-fields`, { signal }),
  });
}

/** The fields enabled on one project, in display order. */
export function useProjectCustomFields(projectId: number | null) {
  return useQuery({
    ...projectCustomFieldsQueryOptions(projectId ?? -1),
    enabled: projectId !== null,
  });
}

/**
 * A definition change is visible everywhere its embedded copy is cached:
 * the workspace library and every project field list. Task queries are not
 * touched here; field metadata does not change task values.
 */
function invalidateCustomFieldDefinitions(queryClient: ReturnType<typeof useQueryClient>): void {
  void queryClient.invalidateQueries({ queryKey: workspaceCustomFieldsPrefixQueryKey });
  void queryClient.invalidateQueries({ queryKey: projectCustomFieldsPrefixQueryKey });
}

/** Project-local field settings also change what the board/list/detail render. */
function invalidateProjectFields(
  queryClient: ReturnType<typeof useQueryClient>,
  projectId: number,
): void {
  void queryClient.invalidateQueries({ queryKey: projectCustomFieldsQueryKey(projectId) });
  invalidateProjectTaskQueries(queryClient, projectId);
  invalidateTaskDetails(queryClient);
}

/** Create a workspace library field (workspace admin+). */
export function useCreateWorkspaceCustomField(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: CustomFieldCreatePayload) => {
      await primeCsrf();
      return apiPost<CustomFieldRead>(`/workspaces/${workspaceId}/custom-fields`, payload);
    },
    onSuccess: () => invalidateCustomFieldDefinitions(queryClient),
  });
}

export interface UpdateWorkspaceCustomFieldVariables {
  fieldId: number;
  payload: CustomFieldPatchPayload;
}

/** Rename/archive a library field or edit its options (workspace admin+). */
export function useUpdateWorkspaceCustomField(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ fieldId, payload }: UpdateWorkspaceCustomFieldVariables) => {
      await primeCsrf();
      return apiPatch<CustomFieldRead>(
        `/workspaces/${workspaceId}/custom-fields/${fieldId}`,
        payload,
      );
    },
    onSuccess: () => invalidateCustomFieldDefinitions(queryClient),
  });
}

/** Delete a library field; 409 field_in_use while a project has it enabled. */
export function useDeleteWorkspaceCustomField(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (fieldId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/workspaces/${workspaceId}/custom-fields/${fieldId}`);
    },
    onSuccess: () => invalidateCustomFieldDefinitions(queryClient),
  });
}

/** Enable a library field on a project (project admin+; 409 at the cap). */
export function useEnableProjectCustomField(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: ProjectCustomFieldCreatePayload) => {
      await primeCsrf();
      return apiPost<ProjectCustomFieldRead>(`/projects/${projectId}/custom-fields`, payload);
    },
    onSuccess: () => invalidateProjectFields(queryClient, projectId),
  });
}

export interface UpdateProjectCustomFieldVariables {
  fieldId: number;
  payload: ProjectCustomFieldPatchPayload;
}

/** Edit required/default for one enabled field (explicit null clears default). */
export function useUpdateProjectCustomField(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ fieldId, payload }: UpdateProjectCustomFieldVariables) => {
      await primeCsrf();
      return apiPatch<ProjectCustomFieldRead>(
        `/projects/${projectId}/custom-fields/${fieldId}`,
        payload,
      );
    },
    onSuccess: () => invalidateProjectFields(queryClient, projectId),
  });
}

/** Disable one field on a project; 409 field_in_use while task values exist. */
export function useDisableProjectCustomField(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (fieldId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/projects/${projectId}/custom-fields/${fieldId}`);
    },
    onSuccess: () => invalidateProjectFields(queryClient, projectId),
  });
}

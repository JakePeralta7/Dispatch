/** Project/task template libraries and instantiation. */
import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import {
  myProjectsQueryKey,
  projectTemplateDetailQueryKey,
  projectTemplatesQueryKey,
  taskTemplateDetailQueryKey,
  taskTemplatesQueryKey,
  workspaceTemplatesPrefixQueryKey,
} from '../queryKeys';
import type {
  Items,
  ProjectTemplateCreatePayload,
  ProjectTemplateDetailRead,
  ProjectTemplateInstantiatePayload,
  ProjectTemplateInstantiateRead,
  ProjectTemplatePatchPayload,
  ProjectTemplateRead,
  TaskTemplateCreatePayload,
  TaskTemplateInstantiatePayload,
  TaskTemplateInstantiateRead,
  TaskTemplatePatchPayload,
  TaskTemplateRead,
} from '../types';
import { primeCsrf } from './common';
import { invalidateProjectTaskQueries, invalidateTaskDetails } from './invalidation';

/** One workspace's project-template library (viewer+). */
export function useProjectTemplates(workspaceId: number | null, includeArchived = false) {
  return useQuery({
    queryKey: projectTemplatesQueryKey(workspaceId ?? -1, includeArchived),
    queryFn: ({ signal }) =>
      apiGet<Items<ProjectTemplateRead>>(
        `/workspaces/${workspaceId}/project-templates?include_archived=${includeArchived}`,
        { signal },
      ),
    enabled: workspaceId !== null,
  });
}

/** One project template with its full snapshot (viewer+). */
export function projectTemplateQueryOptions(workspaceId: number, templateId: number) {
  return queryOptions({
    queryKey: projectTemplateDetailQueryKey(workspaceId, templateId),
    queryFn: ({ signal }) =>
      apiGet<ProjectTemplateDetailRead>(
        `/workspaces/${workspaceId}/project-templates/${templateId}`,
        { signal },
      ),
  });
}

export function useProjectTemplate(workspaceId: number | null, templateId: number | null) {
  return useQuery({
    ...projectTemplateQueryOptions(workspaceId ?? -1, templateId ?? -1),
    enabled: workspaceId !== null && templateId !== null,
  });
}

/** One workspace's task-template library (viewer+). */
export function useTaskTemplates(workspaceId: number | null, includeArchived = false) {
  return useQuery({
    queryKey: taskTemplatesQueryKey(workspaceId ?? -1, includeArchived),
    queryFn: ({ signal }) =>
      apiGet<Items<TaskTemplateRead>>(
        `/workspaces/${workspaceId}/task-templates?include_archived=${includeArchived}`,
        { signal },
      ),
    enabled: workspaceId !== null,
  });
}

export function useTaskTemplate(workspaceId: number | null, templateId: number | null) {
  return useQuery({
    queryKey: taskTemplateDetailQueryKey(workspaceId ?? -1, templateId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<TaskTemplateRead>(`/workspaces/${workspaceId}/task-templates/${templateId}`, {
        signal,
      }),
    enabled: workspaceId !== null && templateId !== null,
  });
}

function invalidateLibraries(queryClient: ReturnType<typeof useQueryClient>): void {
  void queryClient.invalidateQueries({ queryKey: workspaceTemplatesPrefixQueryKey });
}

/** Save a project as a template (project member+). */
export function useCreateProjectTemplate(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: ProjectTemplateCreatePayload) => {
      await primeCsrf();
      return apiPost<ProjectTemplateRead>(`/workspaces/${workspaceId}/project-templates`, payload);
    },
    onSuccess: () => invalidateLibraries(queryClient),
  });
}

export interface UpdateProjectTemplateVariables {
  templateId: number;
  payload: ProjectTemplatePatchPayload;
}

/** Rename/describe/archive a project template (workspace admin+). */
export function useUpdateProjectTemplate(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ templateId, payload }: UpdateProjectTemplateVariables) => {
      await primeCsrf();
      return apiPatch<ProjectTemplateRead>(
        `/workspaces/${workspaceId}/project-templates/${templateId}`,
        payload,
      );
    },
    onSuccess: () => invalidateLibraries(queryClient),
  });
}

/** Delete a project template (workspace admin+). */
export function useDeleteProjectTemplate(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (templateId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/workspaces/${workspaceId}/project-templates/${templateId}`);
    },
    onSuccess: () => invalidateLibraries(queryClient),
  });
}

export interface InstantiateProjectTemplateVariables {
  templateId: number;
  payload: ProjectTemplateInstantiatePayload;
  idempotencyKey?: string;
}

/** Create a project from a template (workspace member+). */
export function useInstantiateProjectTemplate(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      templateId,
      payload,
      idempotencyKey,
    }: InstantiateProjectTemplateVariables) => {
      await primeCsrf();
      return apiPost<ProjectTemplateInstantiateRead>(
        `/workspaces/${workspaceId}/project-templates/${templateId}/instantiate`,
        payload,
        idempotencyKey === undefined
          ? undefined
          : { headers: { 'Idempotency-Key': idempotencyKey } },
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
    },
  });
}

/** Create a reusable task definition (workspace member+). */
export function useCreateTaskTemplate(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: TaskTemplateCreatePayload) => {
      await primeCsrf();
      return apiPost<TaskTemplateRead>(`/workspaces/${workspaceId}/task-templates`, payload);
    },
    onSuccess: () => invalidateLibraries(queryClient),
  });
}

export interface UpdateTaskTemplateVariables {
  templateId: number;
  payload: TaskTemplatePatchPayload;
}

/** Edit a task template (workspace admin+). */
export function useUpdateTaskTemplate(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ templateId, payload }: UpdateTaskTemplateVariables) => {
      await primeCsrf();
      return apiPatch<TaskTemplateRead>(
        `/workspaces/${workspaceId}/task-templates/${templateId}`,
        payload,
      );
    },
    onSuccess: () => invalidateLibraries(queryClient),
  });
}

/** Delete a task template (workspace admin+). */
export function useDeleteTaskTemplate(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (templateId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/workspaces/${workspaceId}/task-templates/${templateId}`);
    },
    onSuccess: () => invalidateLibraries(queryClient),
  });
}

export interface InstantiateTaskTemplateVariables {
  templateId: number;
  payload: TaskTemplateInstantiatePayload;
  idempotencyKey?: string;
}

/** Create a task (and subtasks) from a template inside a project (member+). */
export function useInstantiateTaskTemplate(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      templateId,
      payload,
      idempotencyKey,
    }: InstantiateTaskTemplateVariables) => {
      await primeCsrf();
      return apiPost<TaskTemplateInstantiateRead>(
        `/projects/${projectId}/task-templates/${templateId}/instantiate`,
        payload,
        idempotencyKey === undefined
          ? undefined
          : { headers: { 'Idempotency-Key': idempotencyKey } },
      );
    },
    onSuccess: () => {
      invalidateProjectTaskQueries(queryClient, projectId);
      invalidateTaskDetails(queryClient);
    },
  });
}

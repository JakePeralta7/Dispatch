/** Intake forms: project builder, token lifecycle, submissions and the public fill route. */
import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost, apiRequest } from '../client';
import {
  formQueryKey,
  formSubmissionsPrefixQueryKey,
  formSubmissionsQueryKey,
  formsPrefixQueryKey,
  formsQueryKey,
  projectTasksQueryKey,
  publicFormQueryKey,
} from '../queryKeys';
import type {
  FormAnswerInput,
  FormAttachmentInput,
  FormCreated,
  FormCreatePayload,
  FormPatchPayload,
  FormRead,
  FormSubmissionRead,
  FormTokenRead,
  Items,
  PublicFormRead,
  PublicFormSubmitRead,
} from '../types';
import { primeCsrf } from './common';

function invalidateForms(queryClient: ReturnType<typeof useQueryClient>, projectId: number): void {
  void queryClient.invalidateQueries({ queryKey: formsPrefixQueryKey(projectId) });
}

/** A project's forms (viewer+). */
export function useForms(projectId: number | null) {
  return useQuery({
    queryKey: formsQueryKey(projectId ?? -1),
    queryFn: ({ signal }) => apiGet<Items<FormRead>>(`/projects/${projectId}/forms`, { signal }),
    enabled: projectId !== null,
  });
}

/** One form with its ordered builder fields (viewer+). */
export function formQueryOptions(projectId: number, formId: number) {
  return queryOptions({
    queryKey: formQueryKey(projectId, formId),
    queryFn: ({ signal }) => apiGet<FormRead>(`/projects/${projectId}/forms/${formId}`, { signal }),
  });
}

export function useForm(projectId: number | null, formId: number | null) {
  return useQuery({
    ...formQueryOptions(projectId ?? -1, formId ?? -1),
    enabled: projectId !== null && formId !== null,
  });
}

/** Create a form; the response carries the public token exactly once (admin+). */
export function useCreateForm(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: FormCreatePayload) => {
      await primeCsrf();
      return apiPost<FormCreated>(`/projects/${projectId}/forms`, payload);
    },
    onSuccess: () => invalidateForms(queryClient, projectId),
  });
}

export interface UpdateFormVariables {
  formId: number;
  payload: FormPatchPayload;
}

/** Edit a form; `fields` replaces the ordered list (admin+). */
export function useUpdateForm(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ formId, payload }: UpdateFormVariables) => {
      await primeCsrf();
      return apiPatch<FormRead>(`/projects/${projectId}/forms/${formId}`, payload);
    },
    onSuccess: () => invalidateForms(queryClient, projectId),
  });
}

export function useDeleteForm(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (formId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/projects/${projectId}/forms/${formId}`);
    },
    onSuccess: () => invalidateForms(queryClient, projectId),
  });
}

/** Replace the public token; the old link stops working (admin+). */
export function useRegenerateFormToken(projectId: number, formId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await primeCsrf();
      return apiPost<FormTokenRead>(`/projects/${projectId}/forms/${formId}/token`);
    },
    onSuccess: () => invalidateForms(queryClient, projectId),
  });
}

/** Revoke the public link (idempotent, admin+). */
export function useRevokeFormToken(projectId: number, formId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await primeCsrf();
      await apiDelete<void>(`/projects/${projectId}/forms/${formId}/token`);
    },
    onSuccess: () => invalidateForms(queryClient, projectId),
  });
}

/** Submission history, newest first (viewer+). */
export function useFormSubmissions(projectId: number | null, formId: number | null) {
  return useQuery({
    queryKey: formSubmissionsQueryKey(projectId ?? -1, formId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<FormSubmissionRead>>(
        `/projects/${projectId}/forms/${formId}/submissions?limit=100`,
        { signal },
      ),
    enabled: projectId !== null && formId !== null,
  });
}

export interface SubmitFormVariables {
  values: FormAnswerInput[];
  attachments?: FormAttachmentInput[];
}

/** Submit a form as the signed-in member, creating a task (member+). */
export function useSubmitForm(projectId: number, formId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ values, attachments }: SubmitFormVariables) => {
      await primeCsrf();
      return apiPost<FormSubmissionRead>(
        `/projects/${projectId}/forms/${formId}/submissions`,
        attachments && attachments.length > 0 ? { values, attachments } : { values },
      );
    },
    onSuccess: () => {
      invalidateForms(queryClient, projectId);
      void queryClient.invalidateQueries({
        queryKey: formSubmissionsPrefixQueryKey(projectId),
      });
      void queryClient.invalidateQueries({ queryKey: projectTasksQueryKey(projectId) });
    },
  });
}

/** Sanitized public form for a capability token (no auth). */
export function usePublicForm(token: string | undefined) {
  return useQuery({
    queryKey: publicFormQueryKey(token ?? ''),
    queryFn: ({ signal }) =>
      apiGet<PublicFormRead>(`/public/forms/${encodeURIComponent(token ?? '')}`, { signal }),
    enabled: Boolean(token),
    retry: false,
  });
}

export interface PublicSubmitVariables {
  values: FormAnswerInput[];
  files?: File[];
  honeypot?: string;
}

/** Public submission as multipart: answers JSON plus optional files. */
export function useSubmitPublicForm(token: string) {
  return useMutation({
    mutationFn: async ({ values, files = [], honeypot = '' }: PublicSubmitVariables) => {
      const body = new FormData();
      body.set('values', JSON.stringify(values));
      body.set('website', honeypot);
      for (const file of files) {
        body.append('files', file);
      }
      return apiRequest<PublicFormSubmitRead>(
        `/public/forms/${encodeURIComponent(token)}/submissions`,
        { method: 'POST', body },
      );
    },
  });
}

/** Instance-admin user management and runtime settings. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiGet, apiPatch, apiPost, apiPut } from '../client';
import {
  adminUsersQueryKey,
  meQueryKey,
  schedulerJobsQueryKey,
  schedulerStatusQueryKey,
  settingsQueryKey,
} from '../queryKeys';
import type {
  AdminUserCreatePayload,
  AdminUserPatchPayload,
  InvitationSendResult,
  Items,
  SchedulerJobRead,
  SchedulerStatusRead,
  SettingsRead,
  SettingsUpdateOut,
  SettingsUpdatePayload,
  User,
} from '../types';
import { primeCsrf } from './common';

/** All instance users (GET /admin/users, instance admins only). */
export function useAdminUsers(enabled = true) {
  return useQuery({
    queryKey: adminUsersQueryKey,
    queryFn: ({ signal }) => apiGet<Items<User>>('/admin/users', { signal }),
    enabled,
  });
}

/** Create a user (POST /admin/users); invalidates the admin list. */
export function useCreateAdminUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: AdminUserCreatePayload) => {
      await primeCsrf();
      return apiPost<User>('/admin/users', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminUsersQueryKey });
    },
  });
}

/** Patch a user (PATCH /admin/users/{id}); invalidates list and me. */
export function usePatchAdminUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, payload }: { id: number; payload: AdminUserPatchPayload }) => {
      await primeCsrf();
      return apiPatch<User>(`/admin/users/${id}`, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminUsersQueryKey });
      void queryClient.invalidateQueries({ queryKey: meQueryKey });
    },
  });
}

/** Reset a user's password (POST /admin/users/{id}/reset-password). */
export function useResetAdminUserPassword() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, password }: { id: number; password: string }) => {
      await primeCsrf();
      return apiPost<User>(`/admin/users/${id}/reset-password`, { password });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminUsersQueryKey });
      void queryClient.invalidateQueries({ queryKey: meQueryKey });
    },
  });
}

/** Instance-admin runtime settings (GET /settings; metadata + safe values). */
export function useSettings(enabled = true) {
  return useQuery({
    queryKey: settingsQueryKey,
    queryFn: ({ signal }) => apiGet<SettingsRead>('/settings', { signal }),
    enabled,
  });
}

/** Save runtime settings (PUT /settings); replaces the cached revision/values. */
export function useUpdateSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: SettingsUpdatePayload) => {
      await primeCsrf();
      return apiPut<SettingsUpdateOut>('/settings', payload);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(settingsQueryKey, updated);
    },
  });
}

/** Scheduler loop state and bounded job counts (instance admins only). */
export function useSchedulerStatus(enabled = true) {
  return useQuery({
    queryKey: schedulerStatusQueryKey,
    queryFn: ({ signal }) => apiGet<SchedulerStatusRead>('/admin/scheduler/status', { signal }),
    enabled,
    refetchInterval: 15000,
  });
}

/** Newest-first scheduler job history with optional filters. */
export function useSchedulerJobs(
  filters: { status?: string; kind?: string; limit?: number; offset?: number } = {},
  enabled = true,
) {
  const params = new URLSearchParams();
  if (filters.status) params.set('status', filters.status);
  if (filters.kind) params.set('kind', filters.kind);
  params.set('limit', String(filters.limit ?? 50));
  params.set('offset', String(filters.offset ?? 0));
  const suffix = `?${params.toString()}`;
  return useQuery({
    queryKey: schedulerJobsQueryKey(suffix),
    queryFn: ({ signal }) =>
      apiGet<Items<SchedulerJobRead>>('/admin/scheduler/jobs' + suffix, { signal }),
    enabled,
  });
}

/** Requeue one failed/dead-letter job with a fresh attempt budget. */
export function useRetrySchedulerJob() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (jobId: number) => {
      await primeCsrf();
      return apiPost<SchedulerJobRead>('/admin/scheduler/jobs/' + jobId + '/retry');
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: schedulerJobsQueryKey() });
      void queryClient.invalidateQueries({ queryKey: schedulerStatusQueryKey });
    },
  });
}

/** Reset a user's MFA (break-glass; also revokes their sessions). */
export function useResetAdminUserMfa() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: number) => {
      await primeCsrf();
      await apiPost<void>(`/admin/users/${id}/mfa/reset`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminUsersQueryKey });
    },
  });
}

/** Queue an invitation email for a passwordless user. */
export function useSendAdminUserInvitation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: number) => {
      await primeCsrf();
      return apiPost<InvitationSendResult>(`/admin/users/${id}/invitation`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminUsersQueryKey });
    },
  });
}

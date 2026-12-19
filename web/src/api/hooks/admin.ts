/** Instance-admin user management and runtime settings. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiGet, apiPatch, apiPost, apiPut } from '../client';
import { adminUsersQueryKey, meQueryKey, settingsQueryKey } from '../queryKeys';
import type {
  AdminUserCreatePayload,
  AdminUserPatchPayload,
  Items,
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

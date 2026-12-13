/**
 * TanStack Query hooks: the shared QueryClient defaults plus domain hooks
 * for health, setup/auth, and instance-admin user management. Every hook is
 * a typed apiRequest call behind useQuery/useMutation; mutations prime the
 * CSRF cookie when absent (the client also retries once on a csrf_invalid
 * 403) and invalidate the keys they make stale.
 */

import { QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, apiGet, apiPatch, apiPost, CSRF_COOKIE } from './client';

/**
 * Client-level failures (4xx ApiErrors) are deterministic — retrying them
 * only delays the error state. Transient failures retry twice with backoff.
 */
function shouldRetry(failureCount: number, error: Error): boolean {
  if (error instanceof ApiError && error.status < 500) return false;
  return failureCount < 2;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        retry: shouldRetry,
      },
      mutations: {
        retry: false,
      },
    },
  });
}

export interface HealthStatus {
  status: string;
  version: string;
}

/** Liveness probe (GET /api/v1/healthz); has no database dependency. */
export function useHealthQuery() {
  return useQuery({
    queryKey: ['healthz'],
    queryFn: ({ signal }) => apiGet<HealthStatus>('/healthz', { signal }),
  });
}

// --- auth / setup types (mirror app/api/schemas.py exactly) ----------------

/** UserRead from the backend schemas. */
export interface User {
  id: number;
  username: string;
  email: string | null;
  display_name: string;
  is_instance_admin: boolean;
  is_disabled: boolean;
  last_login_at: string | null;
  created_at: string;
  updated_at: string;
}

/** SetupStatusRead from the backend schemas. */
export interface SetupStatus {
  needs_admin: boolean;
  setup_completed: boolean;
}

export interface LoginPayload {
  username: string;
  password: string;
}

export interface BootstrapPayload {
  setup_token: string;
  username: string;
  display_name: string;
  password: string;
  email?: string | null;
}

export interface AdminUserCreatePayload {
  username: string;
  display_name: string;
  password: string;
  email?: string | null;
  is_instance_admin?: boolean;
}

export interface AdminUserPatchPayload {
  display_name?: string;
  email?: string | null;
  is_disabled?: boolean;
  is_instance_admin?: boolean;
}

/** List envelope used by every collection endpoint (Items[T] in schemas.py). */
export interface Items<T> {
  items: T[];
}

export const setupStatusQueryKey = ['setup-status'] as const;
export const meQueryKey = ['me'] as const;
export const adminUsersQueryKey = ['admin-users'] as const;

function hasCsrfCookie(): boolean {
  // Presence check only; the GET in primeCsrf mints the cookie.
  return document.cookie.includes(`${CSRF_COOKIE}=`);
}

/**
 * Ensure the dispatch_csrf cookie exists before a mutation. The GET sets a
 * fresh cookie; failures are swallowed because the client retries once on
 * csrf_invalid and surfaces a genuine failure as an ApiError.
 */
async function primeCsrf(): Promise<void> {
  if (hasCsrfCookie()) return;
  try {
    await apiGet('/auth/csrf');
  } catch {
    // Forgiving by design: the mutation's own csrf_invalid retry recovers.
  }
}

/** First-run state (GET /setup/status); safe to call before auth. */
export function useSetupStatus() {
  return useQuery({
    queryKey: setupStatusQueryKey,
    queryFn: ({ signal }) => apiGet<SetupStatus>('/setup/status', { signal }),
  });
}

/**
 * Issue/refresh the CSRF cookie (GET /auth/csrf). Disabled by default: it is
 * a priming action, not mounted state; mutation hooks prime on demand.
 */
export function useCsrf() {
  return useQuery({
    queryKey: ['csrf'],
    queryFn: ({ signal }) => apiGet<{ csrf_token: string }>('/auth/csrf', { signal }),
    enabled: false,
    staleTime: 0,
    gcTime: 0,
  });
}

/** The signed-in user (GET /auth/me); 401 throws ApiError when signed out. */
export function useMe() {
  return useQuery({
    queryKey: meQueryKey,
    queryFn: ({ signal }) => apiGet<User>('/auth/me', { signal }),
  });
}

/** Claim first-admin setup (POST /setup/bootstrap); sets session + CSRF cookies. */
export function useBootstrap() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: BootstrapPayload) => {
      await primeCsrf();
      return apiPost<User>('/setup/bootstrap', payload);
    },
    onSuccess: (user) => {
      queryClient.setQueryData(meQueryKey, user);
      void queryClient.invalidateQueries({ queryKey: setupStatusQueryKey });
    },
  });
}

/** Sign in (POST /auth/login); primes CSRF first. */
export function useLogin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: LoginPayload) => {
      await primeCsrf();
      return apiPost<User>('/auth/login', payload);
    },
    onSuccess: (user) => {
      queryClient.setQueryData(meQueryKey, user);
      void queryClient.invalidateQueries({ queryKey: setupStatusQueryKey });
    },
  });
}

/** Sign out (POST /auth/logout); drops the cached current user. */
export function useLogout() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await primeCsrf();
      await apiPost<void>('/auth/logout');
    },
    onSuccess: () => {
      queryClient.removeQueries({ queryKey: meQueryKey });
    },
  });
}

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

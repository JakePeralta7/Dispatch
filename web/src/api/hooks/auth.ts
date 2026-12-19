/** Session, first-run setup and the signed-in user (health included). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiGet, apiPost } from '../client';
import {
  csrfQueryKey,
  healthzQueryKey,
  meQueryKey,
  oidcConfigQueryKey,
  setupStatusQueryKey,
} from '../queryKeys';
import type {
  BootstrapPayload,
  CsrfRead,
  HealthStatus,
  LoginPayload,
  OidcConfig,
  SetupStatus,
  User,
} from '../types';
import { primeCsrf } from './common';

/** Liveness probe (GET /api/v1/healthz); has no database dependency. */
export function useHealthQuery() {
  return useQuery({
    queryKey: healthzQueryKey,
    queryFn: ({ signal }) => apiGet<HealthStatus>('/healthz', { signal }),
  });
}

/** First-run state (GET /setup/status); safe to call before auth. */
export function useSetupStatus() {
  return useQuery({
    queryKey: setupStatusQueryKey,
    queryFn: ({ signal }) => apiGet<SetupStatus>('/setup/status', { signal }),
  });
}

/** Public single-sign-on probe (GET /auth/oidc/config); drives the login-page SSO button. */
export function useOidcConfig() {
  return useQuery({
    queryKey: oidcConfigQueryKey,
    queryFn: ({ signal }) => apiGet<OidcConfig>('/auth/oidc/config', { signal }),
  });
}

/**
 * Issue/refresh the CSRF cookie (GET /auth/csrf). Disabled by default: it is
 * a priming action, not mounted state; mutation hooks prime on demand.
 */
export function useCsrf() {
  return useQuery({
    queryKey: csrfQueryKey,
    queryFn: ({ signal }) => apiGet<CsrfRead>('/auth/csrf', { signal }),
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

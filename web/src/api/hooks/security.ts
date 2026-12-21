/** MFA, session management and the security audit log (E24). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPost } from '../client';
import {
  adminUserSessionsQueryKey,
  meQueryKey,
  mfaStatusQueryKey,
  securityEventsQueryKey,
  sessionsQueryKey,
} from '../queryKeys';
import type {
  Items,
  MfaChallengeResult,
  MfaCodeConfirm,
  MfaDisableRequest,
  MfaEnrollment,
  MfaEnrollmentResult,
  MfaPasswordConfirm,
  MfaStatus,
  RecoveryCodes,
  SecurityEventPage,
  Session,
} from '../types';
import { purgeOfflineCaches } from '../../lib/offline/session';
import { primeCsrf } from './common';

/** Current MFA state of this session (200 for pending/setup-required too). */
export function useMfaStatus(enabled = true) {
  return useQuery({
    queryKey: mfaStatusQueryKey,
    queryFn: ({ signal }) => apiGet<MfaStatus>('/auth/mfa', { signal }),
    enabled,
    retry: false,
  });
}

/** Start TOTP enrollment (one-shot secret + otpauth URI). */
export function useEnrollMfa() {
  return useMutation({
    mutationFn: async () => {
      await primeCsrf();
      return apiPost<MfaEnrollment>('/auth/mfa/enroll');
    },
  });
}

/** Confirm the first TOTP code and receive recovery codes once. */
export function useVerifyMfaEnrollment() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: MfaCodeConfirm) => {
      await primeCsrf();
      return apiPost<MfaEnrollmentResult>('/auth/mfa/enroll/verify', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: mfaStatusQueryKey });
      void queryClient.invalidateQueries({ queryKey: sessionsQueryKey });
      void queryClient.invalidateQueries({ queryKey: meQueryKey });
    },
  });
}

/** Complete a pending login with a TOTP or recovery code. */
export function useMfaChallenge() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: MfaCodeConfirm) => {
      await primeCsrf();
      return apiPost<MfaChallengeResult>('/auth/mfa/challenge', payload);
    },
    onSuccess: (result) => {
      queryClient.setQueryData(meQueryKey, result.user);
      void queryClient.invalidateQueries({ queryKey: mfaStatusQueryKey });
    },
  });
}

/** Turn MFA off (password + a current code). */
export function useDisableMfa() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: MfaDisableRequest) => {
      await primeCsrf();
      await apiPost<void>('/auth/mfa/disable', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: mfaStatusQueryKey });
      void queryClient.invalidateQueries({ queryKey: sessionsQueryKey });
    },
  });
}

/** Replace recovery codes after re-entering the password. */
export function useRegenerateRecoveryCodes() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: MfaPasswordConfirm) => {
      await primeCsrf();
      return apiPost<RecoveryCodes>('/auth/mfa/recovery-codes', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: mfaStatusQueryKey });
    },
  });
}

/** The caller's live server-side sessions. */
export function useSessions() {
  return useQuery({
    queryKey: sessionsQueryKey,
    queryFn: ({ signal }) => apiGet<Items<Session>>('/auth/sessions', { signal }),
  });
}

/** Revoke one own session by id (purging offline data when it is this one). */
export function useRevokeSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      sessionId,
    }: {
      sessionId: number;
      isCurrent: boolean;
    }) => {
      await primeCsrf();
      await apiDelete<void>(`/auth/sessions/${sessionId}`);
    },
    onSuccess: (_data, variables) => {
      void queryClient.invalidateQueries({ queryKey: sessionsQueryKey });
      // A revoked session (especially the current one) must not survive in
      // the me cache or the login page bounces straight back into the shell.
      queryClient.removeQueries({ queryKey: meQueryKey });
      if (variables.isCurrent) {
        // Mirrors logout: a revoked current session must not leave the
        // offline profile or the service-worker API cache usable offline.
        void purgeOfflineCaches();
      }
    },
  });
}

/** Revoke every session except this one. */
export function useRevokeOtherSessions() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await primeCsrf();
      await apiPost<void>('/auth/sessions/revoke-others');
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: sessionsQueryKey });
    },
  });
}

/** Revoke every session including this one (signs out). */
export function useRevokeAllSessions() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await primeCsrf();
      await apiPost<void>('/auth/sessions/revoke-all');
    },
    onSuccess: () => {
      queryClient.clear();
      // Same cleanup as logout: an explicit sign-out-all must not leave the
      // offline identity or API cache behind.
      void purgeOfflineCaches();
    },
  });
}

/** Admin view of one user's live sessions. */
export function useAdminUserSessions(userId: number | null) {
  return useQuery({
    queryKey: adminUserSessionsQueryKey(userId ?? 0),
    queryFn: ({ signal }) =>
      apiGet<Items<Session>>(`/admin/users/${userId ?? 0}/sessions`, { signal }),
    enabled: userId !== null,
  });
}

/** Admin revoke one session of another user. */
export function useAdminRevokeUserSession(userId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (sessionId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/admin/users/${userId}/sessions/${sessionId}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminUserSessionsQueryKey(userId) });
      void queryClient.invalidateQueries({ queryKey: sessionsQueryKey });
    },
  });
}

/** Admin revoke every session of another user. */
export function useAdminRevokeAllUserSessions(userId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await primeCsrf();
      await apiPost<void>(`/admin/users/${userId}/sessions/revoke-all`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminUserSessionsQueryKey(userId) });
      void queryClient.invalidateQueries({ queryKey: sessionsQueryKey });
    },
  });
}

export interface SecurityEventFilters {
  event_type?: string;
  outcome?: string;
  user_id?: number;
  actor_id?: number;
  since?: string;
  until?: string;
  before_id?: number;
  limit?: number;
}

function securityEventParams(filters: SecurityEventFilters): URLSearchParams {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== null && String(value) !== '') {
      params.set(key, String(value));
    }
  }
  return params;
}

/** One newest-first page of the security audit log (instance admins). */
export function useSecurityEvents(filters: SecurityEventFilters) {
  const params = securityEventParams(filters).toString();
  return useQuery({
    queryKey: securityEventsQueryKey(params),
    queryFn: ({ signal }) =>
      apiGet<SecurityEventPage>(`/admin/security-events${params === '' ? '' : `?${params}`}`, {
        signal,
      }),
  });
}

/** Download the filtered audit log as CSV or NDJSON (admin-only). */
export async function downloadSecurityEvents(
  format: 'csv' | 'ndjson',
  filters: SecurityEventFilters,
): Promise<void> {
  const params = securityEventParams({ ...filters, before_id: undefined, limit: undefined });
  params.set('format', format);
  const response = await fetch(`/api/v1/admin/security-events/export?${params.toString()}`, {
    credentials: 'include',
  });
  if (!response.ok) {
    throw new Error(`Export failed (${response.status})`);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `security-events.${format}`;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

/** Notification preferences, mutes, inbox badge, email actions and admin email. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPost, apiPut } from '../client';
import {
  emailOutboxQueryKey,
  emailStatusQueryKey,
  inboxQueryKey,
  inboxUnreadCountQueryKey,
  notificationMutesQueryKey,
  notificationPreferencesQueryKey,
  pushConfigQueryKey,
  pushSubscriptionsQueryKey,
} from '../queryKeys';
import type {
  ActionStatus,
  EmailOutboxRead,
  EmailStatusRead,
  EmailTestResult,
  InboxUnreadCount,
  Items,
  NotificationMuteCreatePayload,
  NotificationMuteRead,
  NotificationPreferenceRead,
  NotificationPreferenceUpdatePayload,
  PushConfigRead,
  PushSubscriptionCreatePayload,
  PushSubscriptionRead,
  UnsubscribeResult,
} from '../types';
import { primeCsrf } from './common';

/** Effective routing settings (GET /notification-preferences). */
export function useNotificationPreferences(enabled = true) {
  return useQuery({
    queryKey: notificationPreferencesQueryKey,
    queryFn: ({ signal }) =>
      apiGet<NotificationPreferenceRead>('/notification-preferences', { signal }),
    enabled,
  });
}

/** Save routing settings (PUT /notification-preferences, versioned). */
export function useUpdateNotificationPreferences() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: NotificationPreferenceUpdatePayload) => {
      await primeCsrf();
      return apiPut<NotificationPreferenceRead>('/notification-preferences', payload);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(notificationPreferencesQueryKey, updated);
      void queryClient.invalidateQueries({ queryKey: inboxQueryKey });
      void queryClient.invalidateQueries({ queryKey: inboxUnreadCountQueryKey });
    },
  });
}

/** Muted projects/tasks (GET /notification-mutes). */
export function useNotificationMutes(enabled = true) {
  return useQuery({
    queryKey: notificationMutesQueryKey,
    queryFn: ({ signal }) => apiGet<Items<NotificationMuteRead>>('/notification-mutes', { signal }),
    enabled,
  });
}

/** Mute one project or task (POST /notification-mutes). */
export function useCreateNotificationMute() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: NotificationMuteCreatePayload) => {
      await primeCsrf();
      return apiPost<NotificationMuteRead>('/notification-mutes', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: notificationMutesQueryKey });
      void queryClient.invalidateQueries({ queryKey: inboxQueryKey });
      void queryClient.invalidateQueries({ queryKey: inboxUnreadCountQueryKey });
    },
  });
}

/** Remove a mute (DELETE /notification-mutes/{id}). */
export function useDeleteNotificationMute() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (muteId: number) => {
      await primeCsrf();
      return apiDelete<void>(`/notification-mutes/${muteId}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: notificationMutesQueryKey });
      void queryClient.invalidateQueries({ queryKey: inboxQueryKey });
      void queryClient.invalidateQueries({ queryKey: inboxUnreadCountQueryKey });
    },
  });
}

/** Web-push availability and the public VAPID key (GET /push/config). */
export function usePushConfig(enabled = true) {
  return useQuery({
    queryKey: pushConfigQueryKey,
    queryFn: ({ signal }) => apiGet<PushConfigRead>('/push/config', { signal }),
    enabled,
    staleTime: 60000,
  });
}

/** The caller's registered push devices (GET /push/subscriptions). */
export function usePushSubscriptions(enabled = true) {
  return useQuery({
    queryKey: pushSubscriptionsQueryKey,
    queryFn: ({ signal }) => apiGet<Items<PushSubscriptionRead>>('/push/subscriptions', { signal }),
    enabled,
  });
}

/** Register this browser's push endpoint (POST /push/subscriptions). */
export function useSubscribePush() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: PushSubscriptionCreatePayload) => {
      await primeCsrf();
      return apiPost<PushSubscriptionRead>('/push/subscriptions', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: pushSubscriptionsQueryKey });
    },
  });
}

/**
 * Remove a push device: by endpoint for this browser (sent in a header, never
 * a query string) or by id for another listed device.
 */
export function useRemovePushSubscription() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (target: { endpoint: string } | { id: number }) => {
      await primeCsrf();
      if ('endpoint' in target) {
        return apiDelete<void>('/push/subscriptions', {
          headers: { 'X-Push-Endpoint': target.endpoint },
        });
      }
      return apiDelete<void>(`/push/subscriptions/${target.id}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: pushSubscriptionsQueryKey });
    },
  });
}

/** Unread inbox entries for the nav badge (GET /inbox/unread-count). */
export function useInboxUnreadCount(enabled = true) {
  return useQuery({
    queryKey: inboxUnreadCountQueryKey,
    queryFn: ({ signal }) => apiGet<InboxUnreadCount>('/inbox/unread-count', { signal }),
    enabled,
    refetchInterval: 60000,
  });
}

/** Disable optional email from an email footer token (public). */
export function useUnsubscribe() {
  return useMutation({
    mutationFn: async (token: string) => {
      await primeCsrf();
      return apiPost<UnsubscribeResult>('/notifications/unsubscribe', { token });
    },
  });
}

/** Ask for a password-reset email (always answers accepted). */
export function useRequestPasswordReset() {
  return useMutation({
    mutationFn: async (usernameOrEmail: string) => {
      await primeCsrf();
      return apiPost<ActionStatus>('/auth/password-reset/request', {
        username_or_email: usernameOrEmail,
      });
    },
  });
}

/** Redeem a reset link and set a new password. */
export function useConfirmPasswordReset() {
  return useMutation({
    mutationFn: async ({ token, newPassword }: { token: string; newPassword: string }) => {
      await primeCsrf();
      return apiPost<ActionStatus>('/auth/password-reset/confirm', {
        token,
        new_password: newPassword,
      });
    },
  });
}

/** Accept an invitation by setting the account's first password. */
export function useAcceptInvitation() {
  return useMutation({
    mutationFn: async ({ token, password }: { token: string; password: string }) => {
      await primeCsrf();
      return apiPost<ActionStatus>('/auth/invitation/accept', { token, password });
    },
  });
}

/** Admin transport readiness and outbox counts (GET /admin/email/status). */
export function useEmailStatus(enabled = true) {
  return useQuery({
    queryKey: emailStatusQueryKey,
    queryFn: ({ signal }) => apiGet<EmailStatusRead>('/admin/email/status', { signal }),
    enabled,
    refetchInterval: 15000,
  });
}

/** Admin outbox history (GET /admin/email/outbox). */
export function useEmailOutbox(
  filters: { status?: string; limit?: number; offset?: number } = {},
  enabled = true,
) {
  const params = new URLSearchParams();
  if (filters.status) params.set('status', filters.status);
  params.set('limit', String(filters.limit ?? 25));
  params.set('offset', String(filters.offset ?? 0));
  const suffix = `?${params.toString()}`;
  return useQuery({
    queryKey: emailOutboxQueryKey(suffix),
    queryFn: ({ signal }) =>
      apiGet<Items<EmailOutboxRead>>(`/admin/email/outbox${suffix}`, { signal }),
    enabled,
  });
}

/** Send a synchronous test email (POST /admin/email/test). */
export function useSendTestEmail() {
  return useMutation({
    mutationFn: async (toAddress?: string) => {
      await primeCsrf();
      return apiPost<EmailTestResult>('/admin/email/test', {
        ...(toAddress ? { to_address: toAddress } : {}),
      });
    },
  });
}

/** Requeue a failed/dead-letter outbox message. */
export function useRetryEmailOutbox() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (outboxId: number) => {
      await primeCsrf();
      return apiPost<EmailOutboxRead>(`/admin/email/outbox/${outboxId}/retry`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: emailOutboxQueryKey() });
      void queryClient.invalidateQueries({ queryKey: emailStatusQueryKey });
    },
  });
}

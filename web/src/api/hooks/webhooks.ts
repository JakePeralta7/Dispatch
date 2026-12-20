/** Project webhook subscriptions and their delivery log (E10). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import {
  webhookDeliveriesPrefixQueryKey,
  webhookDeliveriesQueryKey,
  webhookDeliveryQueryKey,
  webhooksQueryKey,
} from '../queryKeys';
import type {
  Items,
  WebhookDeliveryDetail,
  WebhookDeliveryRead,
  WebhookSubscriptionCreated,
  WebhookSubscriptionCreatePayload,
  WebhookSubscriptionPatchPayload,
  WebhookSubscriptionRead,
} from '../types';
import { primeCsrf } from './common';

/** A project's webhook subscriptions (GET /projects/{id}/webhooks). */
export function useWebhooks(projectId: number | null, enabled = true) {
  return useQuery({
    queryKey: webhooksQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<WebhookSubscriptionRead>>(`/projects/${projectId}/webhooks`, { signal }),
    enabled: projectId !== null && enabled,
  });
}

/** Create a subscription; the response carries the secret exactly once. */
export function useCreateWebhook(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: WebhookSubscriptionCreatePayload) => {
      await primeCsrf();
      return apiPost<WebhookSubscriptionCreated>(`/projects/${projectId}/webhooks`, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: webhooksQueryKey(projectId) });
    },
  });
}

/** Update URL, event types or active flag (PATCH /projects/{id}/webhooks/{wid}). */
export function useUpdateWebhook(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      webhookId,
      payload,
    }: {
      webhookId: number;
      payload: WebhookSubscriptionPatchPayload;
    }) => {
      await primeCsrf();
      return apiPatch<WebhookSubscriptionRead>(
        `/projects/${projectId}/webhooks/${webhookId}`,
        payload,
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: webhooksQueryKey(projectId) });
    },
  });
}

/** Rotate the signing secret; the response carries the new secret once. */
export function useRotateWebhookSecret(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (webhookId: number) => {
      await primeCsrf();
      return apiPost<WebhookSubscriptionCreated>(
        `/projects/${projectId}/webhooks/${webhookId}/rotate-secret`,
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: webhooksQueryKey(projectId) });
    },
  });
}

/** Queue a test delivery for one subscription. */
export function useTestWebhook(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (webhookId: number) => {
      await primeCsrf();
      return apiPost<WebhookDeliveryRead>(`/projects/${projectId}/webhooks/${webhookId}/test`);
    },
    onSuccess: (_delivery, webhookId) => {
      void queryClient.invalidateQueries({
        queryKey: webhookDeliveriesPrefixQueryKey(projectId, webhookId),
      });
    },
  });
}

/** Delete a subscription (and its delivery log). */
export function useDeleteWebhook(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (webhookId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/projects/${projectId}/webhooks/${webhookId}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: webhooksQueryKey(projectId) });
    },
  });
}

/** Newest-first delivery log for one subscription. */
export function useWebhookDeliveries(
  projectId: number,
  webhookId: number | null,
  {
    page = 0,
    limit = 50,
    enabled = true,
  }: { page?: number; limit?: number; enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: webhookDeliveriesQueryKey(projectId, webhookId ?? -1, page),
    queryFn: ({ signal }) =>
      apiGet<Items<WebhookDeliveryRead>>(
        `/projects/${projectId}/webhooks/${webhookId}/deliveries?limit=${limit}&offset=${page * limit}`,
        { signal },
      ),
    enabled: webhookId !== null && enabled,
    // Pending rows change without user action (dispatcher retries); poll
    // only while something is actually in flight.
    refetchInterval: (query) =>
      query.state.data?.items.some((item) => item.status === 'pending') ? 5000 : false,
  });
}

/** One delivery with its stored payload (for the detail panel). */
export function useWebhookDelivery(
  projectId: number,
  webhookId: number | null,
  deliveryId: number | null,
) {
  return useQuery({
    queryKey: webhookDeliveryQueryKey(projectId, webhookId ?? -1, deliveryId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<WebhookDeliveryDetail>(
        `/projects/${projectId}/webhooks/${webhookId}/deliveries/${deliveryId}`,
        { signal },
      ),
    enabled: webhookId !== null && deliveryId !== null,
  });
}

/** Replay a past delivery's exact payload as a new pending delivery. */
export function useReplayWebhookDelivery(projectId: number, webhookId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (deliveryId: number) => {
      await primeCsrf();
      return apiPost<WebhookDeliveryRead>(
        `/projects/${projectId}/webhooks/${webhookId}/deliveries/${deliveryId}/replay`,
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: webhookDeliveriesPrefixQueryKey(projectId, webhookId),
      });
    },
  });
}

/** Personal API tokens (metadata list, create-once, revoke). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPost } from '../client';
import { apiTokensQueryKey } from '../queryKeys';
import type { ApiTokenCreatedRead, ApiTokenCreatePayload, ApiTokenRead, Items } from '../types';
import { primeCsrf } from './common';

/** The caller's API tokens (GET /auth/tokens; metadata only). */
export function useApiTokens() {
  return useQuery({
    queryKey: apiTokensQueryKey,
    queryFn: ({ signal }) => apiGet<Items<ApiTokenRead>>('/auth/tokens', { signal }),
  });
}

/** Create an API token (POST /auth/tokens); plaintext returned once. */
export function useCreateApiToken() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: ApiTokenCreatePayload) => {
      await primeCsrf();
      return apiPost<ApiTokenCreatedRead>('/auth/tokens', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: apiTokensQueryKey });
    },
  });
}

/** Revoke an API token (DELETE /auth/tokens/{id}). */
export function useRevokeApiToken() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (tokenId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/auth/tokens/${tokenId}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: apiTokensQueryKey });
    },
  });
}

/** Saved views: per-user (and project-shared) stored filters plus presentation. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from '../client';
import { savedFiltersQueryKey } from '../queryKeys';
import type {
  Items,
  SavedFilterCreatePayload,
  SavedFilterPatchPayload,
  SavedFilterRead,
} from '../types';
import { primeCsrf } from './common';

/** Views the caller can read (own plus project-shared) (GET /saved-filters). */
export function useSavedFilters() {
  return useQuery({
    queryKey: savedFiltersQueryKey,
    queryFn: ({ signal }) => apiGet<Items<SavedFilterRead>>('/saved-filters', { signal }),
  });
}

/** Store a view (POST /saved-filters). */
export function useCreateSavedFilter() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: SavedFilterCreatePayload) => {
      await primeCsrf();
      return apiPost<SavedFilterRead>('/saved-filters', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: savedFiltersQueryKey });
    },
  });
}

/** Patch a view; a stale `version` is a 409 (PATCH /saved-filters/{id}). */
export function useUpdateSavedFilter() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      filterId,
      payload,
    }: {
      filterId: number;
      payload: SavedFilterPatchPayload;
    }) => {
      await primeCsrf();
      return apiPatch<SavedFilterRead>(`/saved-filters/${filterId}`, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: savedFiltersQueryKey });
    },
  });
}

/** Make a view the caller's default for its project (PUT .../default). */
export function useSetDefaultSavedView() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (filterId: number) => {
      await primeCsrf();
      return apiPut<SavedFilterRead>(`/saved-filters/${filterId}/default`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: savedFiltersQueryKey });
    },
  });
}

/** Clear the caller's default when it points at this view (DELETE .../default). */
export function useClearDefaultSavedView() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (filterId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/saved-filters/${filterId}/default`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: savedFiltersQueryKey });
    },
  });
}

/** Delete a view (DELETE /saved-filters/{id}). */
export function useDeleteSavedFilter() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (filterId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/saved-filters/${filterId}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: savedFiltersQueryKey });
    },
  });
}

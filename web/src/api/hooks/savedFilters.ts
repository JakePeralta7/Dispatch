/** Per-user saved task-filter criteria. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPost } from '../client';
import { savedFiltersQueryKey } from '../queryKeys';
import type { Items, SavedFilterCreatePayload, SavedFilterRead } from '../types';
import { primeCsrf } from './common';

/** The caller's saved filters (GET /saved-filters). */
export function useSavedFilters() {
  return useQuery({
    queryKey: savedFiltersQueryKey,
    queryFn: ({ signal }) => apiGet<Items<SavedFilterRead>>('/saved-filters', { signal }),
  });
}

/** Store a saved filter (POST /saved-filters). */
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

/** Delete a saved filter (DELETE /saved-filters/{id}). */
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

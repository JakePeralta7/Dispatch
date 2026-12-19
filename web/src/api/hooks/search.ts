/** Cross-project search and the derived inbox feed. */
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiGet, apiPost } from '../client';
import { inboxQueryKey, searchQueryKey } from '../queryKeys';
import type {
  InboxEntryRead,
  InboxMarkReadPayload,
  InboxMarkResult,
  Items,
  SearchResultRead,
} from '../types';
import { primeCsrf } from './common';

/** Cross-project task search (GET /search); empty queries stay disabled. */
export function useSearch(q: string, enabled = true) {
  const trimmed = q.trim();
  return useQuery({
    queryKey: searchQueryKey(trimmed),
    queryFn: ({ signal }) =>
      apiGet<Items<SearchResultRead>>(`/search?q=${encodeURIComponent(trimmed)}&limit=20`, {
        signal,
      }),
    enabled: enabled && trimmed !== '',
  });
}

/** One derived inbox page (GET /inbox), newest first with cursor. */
export function fetchInboxPage(
  beforeId?: number,
  signal?: AbortSignal,
): Promise<Items<InboxEntryRead>> {
  const cursor = beforeId === undefined ? '' : `&before_id=${beforeId}`;
  return apiGet<Items<InboxEntryRead>>(`/inbox?limit=50${cursor}`, { signal });
}

/** Derived inbox entries as pages walked by `before_id` (GET /inbox). */
export function useInbox() {
  return useInfiniteQuery({
    queryKey: inboxQueryKey,
    queryFn: ({ signal, pageParam }) => fetchInboxPage(pageParam as number | undefined, signal),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (lastPage) => {
      const items = lastPage.items;
      return items.length === 50 ? items[items.length - 1]?.id : undefined;
    },
  });
}

/** Mark specific inbox entries read (POST /inbox/read). */
export function useMarkInboxRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (activityIds: number[]) => {
      await primeCsrf();
      const payload: InboxMarkReadPayload = { activity_ids: activityIds };
      return apiPost<InboxMarkResult>('/inbox/read', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: inboxQueryKey });
    },
  });
}

/** Mark every matching inbox entry read (POST /inbox/read-all). */
export function useMarkAllInboxRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await primeCsrf();
      return apiPost<InboxMarkResult>('/inbox/read-all');
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: inboxQueryKey });
    },
  });
}

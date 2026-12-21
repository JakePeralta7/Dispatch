/** Cross-project search and the derived inbox feed. */
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiGet, apiPost } from '../client';
import {
  inboxListQueryKey,
  inboxQueryKey,
  inboxUnreadCountQueryKey,
  searchQueryKey,
} from '../queryKeys';
import type {
  InboxEntryRead,
  InboxMarkReadPayload,
  InboxMarkResult,
  Items,
  SearchItems,
} from '../types';
import { primeCsrf } from './common';

/** Cross-project task search (GET /search); empty queries stay disabled. */
export function useSearch(q: string, enabled = true) {
  const trimmed = q.trim();
  return useQuery({
    queryKey: searchQueryKey(trimmed),
    queryFn: ({ signal }) =>
      apiGet<SearchItems>(`/search?q=${encodeURIComponent(trimmed)}&limit=20`, {
        signal,
      }),
    enabled: enabled && trimmed !== '',
  });
}

/** Inbox filters mirrored in the URL (all optional). */
export interface InboxFilters {
  unreadOnly?: boolean;
  projectId?: number | null;
  taskId?: number | null;
  type?: string | null;
}

/** Shared filter params (no limit) for the inbox list and read-all routes. */
export function inboxFilterParams(filters: InboxFilters = {}): URLSearchParams {
  const params = new URLSearchParams();
  if (filters.unreadOnly) params.set('unread_only', 'true');
  if (filters.projectId != null) params.set('project_id', String(filters.projectId));
  if (filters.taskId != null) params.set('task_id', String(filters.taskId));
  if (filters.type) params.set('type', filters.type);
  return params;
}

/** Query string for one filtered inbox page (limit included). */
export function inboxFilterQuery(filters: InboxFilters = {}): string {
  const params = inboxFilterParams(filters);
  params.set('limit', '50');
  return params.toString();
}

/** One derived inbox page (GET /inbox), newest first with cursor. */
export function fetchInboxPage(
  beforeId?: number,
  signal?: AbortSignal,
  filters: InboxFilters = {},
): Promise<Items<InboxEntryRead>> {
  const cursor = beforeId === undefined ? '' : `&before_id=${beforeId}`;
  return apiGet<Items<InboxEntryRead>>(`/inbox?${inboxFilterQuery(filters)}${cursor}`, { signal });
}

/** Derived inbox entries as pages walked by `before_id` (GET /inbox). */
export function useInbox(filters: InboxFilters = {}) {
  const query = inboxFilterQuery(filters);
  return useInfiniteQuery({
    queryKey: inboxListQueryKey(query),
    queryFn: ({ signal, pageParam }) =>
      fetchInboxPage(pageParam as number | undefined, signal, filters),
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
      void queryClient.invalidateQueries({ queryKey: inboxUnreadCountQueryKey });
    },
  });
}

/** Mark every entry matching the active filters read (POST /inbox/read-all). */
export function useMarkAllInboxRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (filters: InboxFilters = {}) => {
      await primeCsrf();
      const query = inboxFilterParams(filters).toString();
      return apiPost<InboxMarkResult>(`/inbox/read-all${query ? `?${query}` : ''}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: inboxQueryKey });
      void queryClient.invalidateQueries({ queryKey: inboxUnreadCountQueryKey });
    },
  });
}

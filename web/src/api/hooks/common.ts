/**
 * Shared plumbing for every hook module: the QueryClient defaults.
 *
 * The client policy is the fleet default from ui-components: staleTime 30s,
 * no refetch on window focus, the shared retry predicate (4xx never,
 * transient failures at most twice) and no mutation retries. Dispatch adds
 * no global override; the one sanctioned escape (gcTime on the CSRF query)
 * stays at its call site in auth.ts. CSRF priming lives in the API client
 * (../client), which mutating requests call before sending.
 */

import { createQueryClient as createSharedQueryClient } from '@jakeperalta7/ui-components/lib/query-client';
import type { QueryClient } from '@tanstack/react-query';

/**
 * The shared fleet QueryClient plus Dispatch's one override: `networkMode:
 * 'always'` for queries and mutations.
 *
 * The TanStack default ('online') PAUSES fetches and mutations while
 * `navigator.onLine` is false, which would (a) hide the service worker's
 * cached API responses from offline reads and (b) keep queued writes from
 * ever reaching the offline queue. Dispatch lets requests run and decides
 * per call: reads are served by the service worker cache, queueable writes
 * fall back to the offline queue, and everything else fails visibly.
 */
export function createQueryClient(): QueryClient {
  const client = createSharedQueryClient();
  const defaults = client.getDefaultOptions();
  client.setDefaultOptions({
    ...defaults,
    queries: { ...defaults.queries, networkMode: 'always' },
    mutations: { ...defaults.mutations, networkMode: 'always' },
  });
  return client;
}

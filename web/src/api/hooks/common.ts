/**
 * Shared plumbing for every hook module: the QueryClient defaults and the
 * CSRF priming step mutations run before their request.
 *
 * The client policy is the fleet default from ui-components: staleTime 30s,
 * no refetch on window focus, the shared retry predicate (4xx never,
 * transient failures at most twice) and no mutation retries. Dispatch adds
 * no global override; the one sanctioned escape (gcTime on the CSRF query)
 * stays at its call site in auth.ts.
 */

import { createQueryClient as createSharedQueryClient } from '@jakeperalta7/ui-components/lib/query-client';
import type { QueryClient } from '@tanstack/react-query';
import { apiGet, CSRF_COOKIE } from '../client';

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

function hasCsrfCookie(): boolean {
  // Presence check only; the GET in primeCsrf mints the cookie.
  return document.cookie.includes(`${CSRF_COOKIE}=`);
}

/**
 * Ensure the dispatch_csrf cookie exists before a mutation. The GET sets a
 * fresh cookie; failures are swallowed because the client retries once on
 * csrf_invalid and surfaces a genuine failure as an ApiError.
 */
export async function primeCsrf(): Promise<void> {
  if (hasCsrfCookie()) return;
  try {
    await apiGet('/auth/csrf');
  } catch {
    // Forgiving by design: the mutation's own csrf_invalid retry recovers.
  }
}

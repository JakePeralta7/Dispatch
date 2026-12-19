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
import { apiGet, CSRF_COOKIE } from '../client';

// Re-exported so every existing `createQueryClient` import keeps working.
export { createQueryClient } from '@jakeperalta7/ui-components/lib/query-client';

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

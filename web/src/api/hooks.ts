/**
 * TanStack Query hooks hub: one barrel over the per-resource modules in
 * ./hooks (auth, admin, tokens, workspaces/projects, tasks, comments,
 * attachments, search/inbox, saved filters), plus the query-key module and
 * the generated-type aliases. Every hook is a typed apiRequest call behind
 * useQuery/useMutation; the client primes the CSRF cookie when a mutating
 * request lacks it (and retries once on a csrf_invalid 403), and mutations
 * invalidate the keys they make stale.
 */

export * from './hooks/admin';
export * from './hooks/attachments';
export * from './hooks/auth';
export * from './hooks/automations';
export * from './hooks/boards';
export * from './hooks/comments';
// One module per resource; this hub only re-exports their surfaces.
export { createQueryClient } from './hooks/common';
export * from './hooks/customFields';
export * from './hooks/dashboards';
export * from './hooks/forms';
export * from './hooks/goals';
export { invalidateProjectTaskQueries } from './hooks/invalidation';
export * from './hooks/members';
export * from './hooks/notifications';
export * from './hooks/overview';
export * from './hooks/projects';
export * from './hooks/savedFilters';
export * from './hooks/search';
export * from './hooks/security';
export * from './hooks/sharing';
export * from './hooks/statuses';
export * from './hooks/tasks';
export * from './hooks/templates';
export * from './hooks/timeTracking';
export * from './hooks/tokens';
export * from './hooks/webhooks';
export * from './hooks/workload';
export * from './hooks/workspaces';
// Query keys moved to the leaf ./queryKeys module; re-exported so every
// existing `from './hooks'` import keeps working.
export * from './queryKeys';

/**
 * Generated-type aliases (./types) re-exported wholesale so existing imports
 * from './hooks' keep working without a hand-maintained list.
 */
export type * from './types';

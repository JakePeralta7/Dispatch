/**
 * Centralized realtime cadences (catalog F6).
 *
 * Dispatch does not poll with query refetch intervals: the WebSocket
 * change stream is the realtime path, and its frames only
 * invalidate/refetch — they are never a source of truth (the HTTP
 * refetch is). The cadences below are the timer values that behaviour
 * runs on; they moved here from scattered constructor defaults so there
 * is exactly one place to read or change them. Values are unchanged by
 * the move (cadence changes are behavioural and out of scope here).
 *
 * Deliberately not here: the HTTP request timeout (api/client.ts, the
 * F2 client contract), query staleTime defaults (api/hooks.ts cache
 * policy), and the board drag-settle safety timeout (a UI interaction
 * timer, not a polling/realtime cadence).
 */

export const POLLING_CONFIG = {
  /** Minimum spacing between dirty-project flushes (at most one per second). */
  REALTIME_DIRTY_FLUSH_MS: 1000,

  /** First reconnect delay; doubles on each failed attempt. */
  REALTIME_RECONNECT_BASE_MS: 1000,

  /** Ceiling for the reconnect backoff. */
  REALTIME_RECONNECT_MAX_MS: 30_000,

  /** WebSocket keepalive ping cadence. */
  REALTIME_PING_MS: 45_000,
} as const;

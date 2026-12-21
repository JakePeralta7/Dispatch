/**
 * Shapes for the offline write queue.
 *
 * The queue stores only what a replay needs: the API path, the JSON body,
 * an optional idempotency key and the task version the write was based on.
 * Auth material (session cookies, CSRF tokens, API tokens) is never stored:
 * cookies travel with the replay request, and the CSRF cookie is re-read at
 * send time by the API client.
 */

export type QueueOperationKind = 'create-task' | 'comment' | 'update-task';

export type QueueOperationStatus = 'pending' | 'syncing' | 'synced' | 'failed' | 'conflict';

/** Server-reported version conflict (HTTP 409 `version_conflict`). */
export interface QueueConflict {
  message: string;
  /** Current server version, when the replayed error exposed it. */
  currentVersion?: number;
}

/** One persisted write waiting for (or done with) a replay. */
export interface QueuedOperation {
  /** Client-generated id; stable across reloads. */
  id: string;
  kind: QueueOperationKind;
  status: QueueOperationStatus;
  /** Human label for the queue panel, e.g. `Create task "Fix login"`. */
  label: string;
  /** Project scope for navigation/invalidation; null when unknown. */
  projectId: number | null;
  /** Task the write targets; null for task creation. */
  taskId: number | null;
  method: 'POST' | 'PATCH';
  /** API path relative to `/api/v1`. */
  path: string;
  body: unknown;
  /** Sent as `Idempotency-Key` where the API supports it (task create). */
  idempotencyKey?: string;
  /** Task version the body was based on (optimistic concurrency). */
  expectedVersion?: number;
  createdAt: number;
  updatedAt: number;
  attempts: number;
  /** Earliest time a retryable failure may be attempted again. */
  nextAttemptAt?: number;
  lastError?: string;
  conflict?: QueueConflict;
  syncedAt?: number;
}

/** What a caller hands to `OfflineQueue.enqueue`; the queue fills the rest. */
export interface QueueOperationInput {
  kind: QueueOperationKind;
  label: string;
  projectId: number | null;
  taskId: number | null;
  method: 'POST' | 'PATCH';
  path: string;
  body: unknown;
  idempotencyKey?: string;
  expectedVersion?: number;
}

/**
 * Queue-aware write helpers used by the mutation hooks.
 *
 * `runOrQueue` runs the request when the network is presumably up and falls
 * back to the offline queue on a network failure, so the hooks keep one code
 * path for both cases. Only non-destructive writes are queueable: create,
 * comment and field/status updates. Deletes and bulk operations never queue
 * (a blind replay could destroy data), matching the queue's kind union.
 */
import type { TaskCreatePayload, TaskPatchPayload } from '../../api/types';
import type { OfflineQueue } from './queue';
import { isNetworkError } from './queue';
import { enqueueOfflineOperation, getOfflineQueue } from './queueClient';
import type { QueuedOperation, QueueOperationInput } from './types';

export interface QueuedWrite {
  queued: true;
  operation: QueuedOperation;
}

export function isQueuedWrite(value: unknown): value is QueuedWrite {
  return (
    value !== null &&
    typeof value === 'object' &&
    (value as { queued?: unknown }).queued === true &&
    typeof (value as { operation?: unknown }).operation === 'object'
  );
}

export function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `offline-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export function createTaskOperation(
  projectId: number,
  payload: TaskCreatePayload,
  idempotencyKey: string,
): QueueOperationInput {
  return {
    kind: 'create-task',
    label: `Create task "${payload.title}"`,
    projectId,
    taskId: null,
    method: 'POST',
    path: `/projects/${projectId}/tasks`,
    body: payload,
    idempotencyKey,
  };
}

export function commentOperation(
  taskId: number,
  projectId: number | null,
  body: Record<string, unknown>,
): QueueOperationInput {
  return {
    kind: 'comment',
    label: `Comment on task #${taskId}`,
    projectId,
    taskId,
    method: 'POST',
    path: `/tasks/${taskId}/comments`,
    body,
  };
}

const UPDATE_FIELD_LIMIT = 3;

function describeUpdateFields(payload: TaskPatchPayload): string {
  const fields = Object.keys(payload).filter((field) => field !== 'version');
  const shown = fields.slice(0, UPDATE_FIELD_LIMIT).join(', ');
  const rest = fields.length - UPDATE_FIELD_LIMIT;
  return rest > 0 ? `${shown} +${rest} more` : shown;
}

export function updateTaskOperation(
  taskId: number,
  projectId: number | null,
  payload: TaskPatchPayload,
): QueueOperationInput {
  return {
    kind: 'update-task',
    label: `Update ${describeUpdateFields(payload)} on task #${taskId}`,
    projectId,
    taskId,
    method: 'PATCH',
    path: `/tasks/${taskId}`,
    body: payload,
    ...(typeof payload.version === 'number' ? { expectedVersion: payload.version } : {}),
  };
}

export interface RunOrQueueOptions<T> {
  request: () => Promise<T>;
  queue: () => QueueOperationInput;
  isOnline?: () => boolean;
  /** Queue instance (the per-user one from context in the app). */
  offlineQueue?: OfflineQueue;
  /**
   * Whether a failed/offline write may be queued. False in cold offline
   * reopen, where the identity is only the stored profile: a queued write
   * would later be sent as whichever account signs in.
   */
  allowQueue?: boolean;
}

/** Shown when a write is refused because the session is not verified. */
export const OFFLINE_READ_ONLY_MESSAGE =
  "You're offline. Reconnect to make changes - nothing is saved until then.";

/**
 * Run `request`, or enqueue `queue()` when offline / on a network failure.
 * Non-network errors propagate to the caller unchanged (a 409 still reaches
 * the conflict UI immediately).
 */
export async function runOrQueue<T>(options: RunOrQueueOptions<T>): Promise<T | QueuedWrite> {
  const isOnline =
    options.isOnline ?? (() => typeof navigator === 'undefined' || navigator.onLine !== false);
  const allowQueue = options.allowQueue ?? true;

  const enqueue = async (): Promise<QueuedWrite> => {
    if (!allowQueue) throw new Error(OFFLINE_READ_ONLY_MESSAGE);
    const operation = await enqueueOfflineOperation(
      options.offlineQueue ?? getOfflineQueue(),
      options.queue(),
    );
    return { queued: true, operation };
  };

  if (!isOnline()) return enqueue();
  try {
    return await options.request();
  } catch (error) {
    if (!isNetworkError(error)) throw error;
    return enqueue();
  }
}

/**
 * Offline write queue: persist writes made while the network is down, replay
 * them in order when it returns, and surface per-operation outcome.
 *
 * Semantics:
 * - Replay is sequential FIFO and single-flight. A transport failure that
 *   looks like a network error stops the run (the server is unreachable;
 *   later operations would fail too) and leaves the operation pending.
 * - HTTP errors that are not conflicts mark the operation failed (a 4xx will
 *   not fix itself); 409/version_conflict marks it conflict so the UI can
 *   offer a resolution instead of silently overwriting server changes.
 * - Consecutive task updates coalesce into one operation: the first queued
 *   version stays the base (optimistic concurrency), later field changes
 *   merge into the same body, so a chain of offline edits replays as one
 *   PATCH instead of conflicting with itself.
 * - Synced operations are kept for a day (visible feedback), then pruned.
 */
import type { QueueStore } from './storage';
import type {
  QueueConflict,
  QueuedOperation,
  QueueOperationInput,
  QueueOperationStatus,
} from './types';

/** Sends one operation; resolves on 2xx and throws otherwise. */
export type QueueTransport = (operation: QueuedOperation) => Promise<void>;

export interface QueueSnapshot {
  operations: readonly QueuedOperation[];
  /** Pending plus in-flight operations. */
  pending: number;
  conflicts: number;
  failed: number;
  synced: number;
  total: number;
  isReplaying: boolean;
}

export interface ReplaySummary {
  attempted: number;
  succeeded: number;
  conflicts: number;
  failed: number;
  /** The run stopped because the network (or a network error) intervened. */
  stoppedOffline: boolean;
}

export interface OfflineQueueOptions {
  store: QueueStore;
  now?: () => number;
  createId?: () => string;
  isOnline?: () => boolean;
}

const SYNCED_RETENTION_MS = 24 * 60 * 60 * 1000;
export const MAX_QUEUED_OPERATIONS = 100;

interface ErrorShape {
  status?: unknown;
  code?: unknown;
  name?: unknown;
  body?: unknown;
}

function shapeOf(error: unknown): ErrorShape {
  return error !== null && typeof error === 'object' ? (error as ErrorShape) : {};
}

/** Network failure (fetch rejected or the shared client's status 0). */
export function isNetworkError(error: unknown): boolean {
  const shape = shapeOf(error);
  if (shape.status === 0) return true;
  if (shape.code === 'network_error') return true;
  return shape.name === 'TypeError';
}

/** Optimistic-concurrency conflict (409 / version_conflict). */
export function isVersionConflict(error: unknown): boolean {
  const shape = shapeOf(error);
  return shape.status === 409 || shape.code === 'version_conflict';
}

export function readableError(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return 'The request failed.';
}

/** The server's current version from a conflict body, when it exposes one. */
export function currentVersionFromError(error: unknown): number | undefined {
  const body = shapeOf(error).body;
  if (body === null || typeof body !== 'object') return undefined;
  const record = body as Record<string, unknown>;
  const direct = record.current_version ?? record.version;
  if (typeof direct === 'number' && Number.isInteger(direct)) return direct;
  const detail = record.detail;
  if (detail !== null && typeof detail === 'object') {
    const nested = (detail as Record<string, unknown>).current_version;
    if (typeof nested === 'number' && Number.isInteger(nested)) return nested;
  }
  return undefined;
}

function emptySnapshot(isReplaying = false): QueueSnapshot {
  return {
    operations: [],
    pending: 0,
    conflicts: 0,
    failed: 0,
    synced: 0,
    total: 0,
    isReplaying,
  };
}

function buildSnapshot(
  operations: readonly QueuedOperation[],
  isReplaying: boolean,
): QueueSnapshot {
  let pending = 0;
  let conflicts = 0;
  let failed = 0;
  let synced = 0;
  for (const operation of operations) {
    switch (operation.status) {
      case 'pending':
      case 'syncing':
        pending += 1;
        break;
      case 'conflict':
        conflicts += 1;
        break;
      case 'failed':
        failed += 1;
        break;
      case 'synced':
        synced += 1;
        break;
    }
  }
  return {
    operations,
    pending,
    conflicts,
    failed,
    synced,
    total: operations.length,
    isReplaying,
  };
}

function defaultId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `op-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function pruneOperations(operations: readonly QueuedOperation[], now: number): QueuedOperation[] {
  return operations.filter(
    (operation) =>
      operation.status !== 'synced' ||
      operation.syncedAt === undefined ||
      now - operation.syncedAt < SYNCED_RETENTION_MS,
  );
}

export class OfflineQueue {
  private readonly store: QueueStore;
  private readonly now: () => number;
  private readonly createId: () => string;
  private readonly isOnline: () => boolean;

  private operations: QueuedOperation[] = [];
  private snapshot: QueueSnapshot = emptySnapshot();
  private readonly listeners = new Set<(snapshot: QueueSnapshot) => void>();
  private loading: Promise<void> | null = null;
  private replaying: Promise<ReplaySummary> | null = null;

  constructor(options: OfflineQueueOptions) {
    this.store = options.store;
    this.now = options.now ?? (() => Date.now());
    this.createId = options.createId ?? defaultId;
    this.isOnline =
      options.isOnline ?? (() => typeof navigator === 'undefined' || navigator.onLine !== false);
  }

  /** Load persisted operations once; safe to call from every subscriber. */
  init(): Promise<void> {
    this.loading ??= (async () => {
      this.operations = pruneOperations(await this.store.read(), this.now());
      this.publish();
    })();
    return this.loading;
  }

  /**
   * Re-read persisted operations (another tab may have replayed them).
   * A no-op while this instance is replaying, so it never fights itself.
   */
  async reload(): Promise<void> {
    if (this.replaying !== null) return;
    this.operations = pruneOperations(await this.store.read(), this.now());
    this.publish();
  }

  subscribe(listener: (snapshot: QueueSnapshot) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  getSnapshot(): QueueSnapshot {
    return this.snapshot;
  }

  hasReplayable(): boolean {
    return this.operations.some((operation) => operation.status === 'pending');
  }

  /**
   * Persist one write. A pending update for the same task is merged instead
   * of appended (see the module comment); the merged operation keeps the
   * original id, creation time and base version.
   */
  async enqueue(input: QueueOperationInput): Promise<QueuedOperation> {
    await this.init();
    const now = this.now();
    if (input.kind === 'update-task' && input.taskId !== null) {
      const existing = this.operations.find(
        (operation) =>
          operation.kind === 'update-task' &&
          operation.taskId === input.taskId &&
          operation.status === 'pending',
      );
      if (existing) {
        const base = existing.body as Record<string, unknown>;
        const incoming = input.body as Record<string, unknown>;
        const mergedBody: Record<string, unknown> = { ...base, ...incoming };
        // Keep the first operation's base version: that is the server
        // version every merged field edit was made against.
        if ('version' in base) mergedBody.version = base.version;
        const merged: QueuedOperation = {
          ...existing,
          body: mergedBody,
          label: input.label,
          updatedAt: now,
        };
        this.operations = this.operations.map((operation) =>
          operation.id === existing.id ? merged : operation,
        );
        await this.persistAndPublish();
        return merged;
      }
    }

    const operation: QueuedOperation = {
      ...input,
      id: this.createId(),
      status: 'pending',
      createdAt: now,
      updatedAt: now,
      attempts: 0,
    };
    const activeCount = this.operations.filter((candidate) => candidate.status !== 'synced').length;
    if (activeCount >= MAX_QUEUED_OPERATIONS) {
      throw new Error(
        'The offline queue is full. Reconnect and sync, or remove some queued changes.',
      );
    }
    this.operations = [...this.operations, operation];
    await this.persistAndPublish();
    return operation;
  }

  /** Replay every pending operation; single-flight across callers. */
  async replay(transport: QueueTransport): Promise<ReplaySummary> {
    await this.init();
    this.replaying ??= this.runReplay(transport).finally(() => {
      this.replaying = null;
      this.publish();
    });
    return this.replaying;
  }

  private async runReplay(transport: QueueTransport): Promise<ReplaySummary> {
    const summary: ReplaySummary = {
      attempted: 0,
      succeeded: 0,
      conflicts: 0,
      failed: 0,
      stoppedOffline: false,
    };
    const candidates = [...this.operations]
      .filter((operation) => operation.status === 'pending')
      .sort((a, b) => a.createdAt - b.createdAt);
    for (const candidate of candidates) {
      if (!this.isOnline()) {
        summary.stoppedOffline = true;
        break;
      }
      const operation = this.find(candidate.id);
      if (operation === undefined || operation.status !== 'pending') continue;
      summary.attempted += 1;
      this.replace(operation.id, { status: 'syncing' });
      this.publish();
      try {
        await transport(operation);
        this.replace(operation.id, {
          status: 'synced',
          syncedAt: this.now(),
          lastError: undefined,
          conflict: undefined,
        });
        summary.succeeded += 1;
      } catch (error) {
        if (isVersionConflict(error)) {
          const currentVersion = currentVersionFromError(error);
          const conflict: QueueConflict = {
            message: readableError(error),
            ...(currentVersion === undefined ? {} : { currentVersion }),
          };
          this.replace(operation.id, {
            status: 'conflict',
            attempts: operation.attempts + 1,
            conflict,
            lastError: readableError(error),
          });
          summary.conflicts += 1;
        } else if (isNetworkError(error)) {
          this.replace(operation.id, {
            status: 'pending',
            attempts: operation.attempts + 1,
            lastError: readableError(error),
          });
          summary.stoppedOffline = true;
          await this.persist();
          break;
        } else {
          this.replace(operation.id, {
            status: 'failed',
            attempts: operation.attempts + 1,
            lastError: readableError(error),
          });
          summary.failed += 1;
        }
      }
      await this.persist();
      this.publish();
    }
    this.operations = pruneOperations(this.operations, this.now());
    await this.persist();
    this.publish();
    return summary;
  }

  /** Drop a queued operation (only when it is not in flight). */
  async cancel(id: string): Promise<boolean> {
    await this.init();
    const operation = this.find(id);
    if (operation === undefined || operation.status === 'syncing') return false;
    this.operations = this.operations.filter((candidate) => candidate.id !== id);
    await this.persistAndPublish();
    return true;
  }

  /** Put a failed operation back in line for another replay. */
  async retry(id: string): Promise<boolean> {
    await this.init();
    const operation = this.find(id);
    if (operation === undefined) return false;
    if (operation.status !== 'failed' && operation.status !== 'pending') return false;
    this.replace(id, { status: 'pending', lastError: undefined, attempts: 0 });
    await this.persistAndPublish();
    return true;
  }

  /**
   * Resolve a version conflict by rebasing the stored body on the current
   * server version (the caller fetches it); the operation becomes pending so
   * the next replay sends it with the fresh expected version.
   */
  async resolveConflict(id: string, resolution: { version: number }): Promise<boolean> {
    await this.init();
    const operation = this.find(id);
    if (operation === undefined || operation.status !== 'conflict') return false;
    const body =
      operation.body !== null && typeof operation.body === 'object'
        ? { ...(operation.body as Record<string, unknown>), version: resolution.version }
        : operation.body;
    this.replace(id, {
      status: 'pending',
      body,
      expectedVersion: resolution.version,
      attempts: 0,
      conflict: undefined,
      lastError: undefined,
    });
    await this.persistAndPublish();
    return true;
  }

  private find(id: string): QueuedOperation | undefined {
    return this.operations.find((operation) => operation.id === id);
  }

  private replace(id: string, patch: Partial<QueuedOperation>): void {
    this.operations = this.operations.map((operation) =>
      operation.id === id ? { ...operation, ...patch, updatedAt: this.now() } : operation,
    );
  }

  private async persistAndPublish(): Promise<void> {
    await this.persist();
    this.publish();
  }

  private async persist(): Promise<void> {
    await this.store.write(this.operations);
  }

  private publish(): void {
    this.snapshot = buildSnapshot(this.operations, this.replaying !== null);
    for (const listener of this.listeners) listener(this.snapshot);
  }
}

export function queuedLabelForStatus(status: QueueOperationStatus): string {
  switch (status) {
    case 'pending':
      return 'Pending';
    case 'syncing':
      return 'Syncing';
    case 'synced':
      return 'Synced';
    case 'failed':
      return 'Failed';
    case 'conflict':
      return 'Conflict';
  }
}

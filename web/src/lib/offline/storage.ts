/**
 * Persistence for the offline queue: one JSON array of operations per user.
 *
 * IndexedDB is the primary store (large comment bodies fit comfortably);
 * localStorage is the fallback when IndexedDB is unavailable, and an
 * in-memory store keeps non-browser environments (tests, SSR) working.
 * Every store is namespaced by user id: queued writes never cross accounts,
 * and a second user on the same browser cannot read or replay the first's
 * operations. Nothing here stores credentials: see `types.ts`.
 */
import type { QueuedOperation } from './types';

export interface QueueStore {
  read(): Promise<QueuedOperation[]>;
  write(operations: readonly QueuedOperation[]): Promise<void>;
}

/** Storage key prefix; the user id is appended (see `queueStorageKey`). */
export const QUEUE_STORAGE_PREFIX = 'dispatch:offline-queue:v2';

/** Per-user storage key: the queue never crosses accounts. */
export function queueStorageKey(userId: number | null): string {
  return `${QUEUE_STORAGE_PREFIX}:user:${userId === null ? 'anonymous' : userId}`;
}

const DB_NAME = 'dispatch-offline';
const DB_VERSION = 2;
const OBJECT_STORE = 'queue';

const OPERATION_STATUSES = new Set(['pending', 'syncing', 'synced', 'failed', 'conflict']);

function isQueuedOperation(value: unknown): value is QueuedOperation {
  if (value === null || typeof value !== 'object') return false;
  const record = value as Record<string, unknown>;
  return (
    typeof record.id === 'string' &&
    typeof record.kind === 'string' &&
    typeof record.status === 'string' &&
    OPERATION_STATUSES.has(record.status) &&
    typeof record.label === 'string' &&
    typeof record.method === 'string' &&
    typeof record.path === 'string' &&
    typeof record.createdAt === 'number' &&
    typeof record.updatedAt === 'number' &&
    typeof record.attempts === 'number'
  );
}

/** Drop malformed rows instead of failing the whole queue on boot. */
export function parseStoredOperations(raw: unknown): QueuedOperation[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter(isQueuedOperation).map((operation) => ({
    ...operation,
    projectId: typeof operation.projectId === 'number' ? operation.projectId : null,
    taskId: typeof operation.taskId === 'number' ? operation.taskId : null,
    // A stored `syncing` row means the tab died mid-replay: it is retryable.
    status: operation.status === 'syncing' ? 'pending' : operation.status,
  }));
}

export class MemoryQueueStore implements QueueStore {
  private operations: QueuedOperation[];

  constructor(initial: readonly QueuedOperation[] = []) {
    this.operations = [...initial];
  }

  async read(): Promise<QueuedOperation[]> {
    return this.operations.map((operation) => ({ ...operation }));
  }

  async write(operations: readonly QueuedOperation[]): Promise<void> {
    this.operations = operations.map((operation) => ({ ...operation }));
  }
}

export class LocalStorageQueueStore implements QueueStore {
  constructor(
    private readonly storage: Storage = window.localStorage,
    private readonly key: string = queueStorageKey(null),
  ) {}

  /**
   * Read errors propagate (the queue must not mistake "unavailable" for
   * "empty"). A corrupt payload is quarantined under a side key before the
   * live key is cleared, so the next persist cannot silently destroy it.
   */
  async read(): Promise<QueuedOperation[]> {
    const raw = this.storage.getItem(this.key);
    if (raw === null) return [];
    try {
      return parseStoredOperations(JSON.parse(raw));
    } catch {
      this.storage.setItem(`${this.key}:corrupt:${Date.now()}`, raw);
      this.storage.removeItem(this.key);
      return [];
    }
  }

  async write(operations: readonly QueuedOperation[]): Promise<void> {
    this.storage.setItem(this.key, JSON.stringify(operations));
  }
}

/** IndexedDB-backed store: one record per user namespace. */
export class IndexedDbQueueStore implements QueueStore {
  private database: Promise<IDBDatabase> | null = null;
  private readonly recordKey: string;

  constructor(userId: number | null = null) {
    this.recordKey = `operations:${userId === null ? 'anonymous' : userId}`;
  }

  private open(): Promise<IDBDatabase> {
    if (this.database !== null) return this.database;
    const opening = new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(OBJECT_STORE)) db.createObjectStore(OBJECT_STORE);
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error ?? new Error('IndexedDB open failed.'));
      request.onblocked = () => reject(new Error('IndexedDB is blocked by another tab.'));
    });
    this.database = opening;
    // A failed open must be retried next time instead of being cached forever.
    opening.catch(() => {
      if (this.database === opening) this.database = null;
    });
    return opening;
  }

  private async run<T>(
    mode: IDBTransactionMode,
    action: (store: IDBObjectStore) => IDBRequest<T>,
  ): Promise<T> {
    const db = await this.open();
    return new Promise<T>((resolve, reject) => {
      const transaction = db.transaction(OBJECT_STORE, mode);
      const request = action(transaction.objectStore(OBJECT_STORE));
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error ?? new Error('IndexedDB request failed.'));
      transaction.onabort = () =>
        reject(transaction.error ?? new Error('IndexedDB transaction aborted.'));
    });
  }

  /** Errors propagate: an unavailable database is not an empty queue. */
  async read(): Promise<QueuedOperation[]> {
    const raw = await this.run<unknown>('readonly', (store) => store.get(this.recordKey));
    return parseStoredOperations(raw);
  }

  async write(operations: readonly QueuedOperation[]): Promise<void> {
    await this.run<IDBValidKey>('readwrite', (store) => store.put([...operations], this.recordKey));
  }
}

/** Pick the best available store for this environment and user. */
export function createQueueStore(userId: number | null = null): QueueStore {
  if (typeof window === 'undefined') return new MemoryQueueStore();
  if (typeof indexedDB !== 'undefined') return new IndexedDbQueueStore(userId);
  if (window.localStorage)
    return new LocalStorageQueueStore(window.localStorage, queueStorageKey(userId));
  return new MemoryQueueStore();
}

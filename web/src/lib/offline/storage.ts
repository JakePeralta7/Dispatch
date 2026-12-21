/**
 * Persistence for the offline queue: one JSON array of operations.
 *
 * IndexedDB is the primary store (large comment bodies fit comfortably);
 * localStorage is the fallback when IndexedDB is unavailable, and an
 * in-memory store keeps non-browser environments (tests, SSR) working.
 * Nothing here stores credentials: see `types.ts`.
 */
import type { QueuedOperation } from './types';

export interface QueueStore {
  read(): Promise<QueuedOperation[]>;
  write(operations: readonly QueuedOperation[]): Promise<void>;
}

export const QUEUE_STORAGE_KEY = 'dispatch:offline-queue:v1';

const DB_NAME = 'dispatch-offline';
const DB_VERSION = 1;
const OBJECT_STORE = 'queue';
const RECORD_KEY = 'operations';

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
    private readonly key: string = QUEUE_STORAGE_KEY,
  ) {}

  async read(): Promise<QueuedOperation[]> {
    try {
      const raw = this.storage.getItem(this.key);
      return raw === null ? [] : parseStoredOperations(JSON.parse(raw));
    } catch {
      // Corrupt or unavailable storage must not brick the app.
      return [];
    }
  }

  async write(operations: readonly QueuedOperation[]): Promise<void> {
    this.storage.setItem(this.key, JSON.stringify(operations));
  }
}

/** IndexedDB-backed store with a lazily opened single-record object store. */
export class IndexedDbQueueStore implements QueueStore {
  private database: Promise<IDBDatabase> | null = null;

  private open(): Promise<IDBDatabase> {
    this.database ??= new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(OBJECT_STORE)) db.createObjectStore(OBJECT_STORE);
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error ?? new Error('IndexedDB open failed.'));
    });
    return this.database;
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

  async read(): Promise<QueuedOperation[]> {
    try {
      const raw = await this.run<unknown>('readonly', (store) => store.get(RECORD_KEY));
      return parseStoredOperations(raw);
    } catch {
      return [];
    }
  }

  async write(operations: readonly QueuedOperation[]): Promise<void> {
    await this.run<IDBValidKey>('readwrite', (store) => store.put([...operations], RECORD_KEY));
  }
}

/** Pick the best available store for this environment. */
export function createQueueStore(): QueueStore {
  if (typeof window === 'undefined') return new MemoryQueueStore();
  if (typeof indexedDB !== 'undefined') return new IndexedDbQueueStore();
  if (window.localStorage) return new LocalStorageQueueStore(window.localStorage);
  return new MemoryQueueStore();
}

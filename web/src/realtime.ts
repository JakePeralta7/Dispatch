import { useQueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import { apiGet, apiPost, CSRF_COOKIE } from './api/client';
import {
  boardColumnsQueryKey,
  fetchProjectActivity,
  myTasksQueryKey,
  projectOverviewQueryKey,
  projectQueryKey,
  projectStatusUpdatesQueryKey,
  projectTasksQueryKey,
  statusUpdateCommentsPrefixQueryKey,
} from './api/hooks';
import type { TicketRead } from './api/types';
import { POLLING_CONFIG } from './lib/pollingConfig';

/**
 * Realtime client for the /api/v1/ws change stream.
 *
 * Discipline (Task 3 ruling, refined by the Task 9 controller):
 * - Socket payloads are never trusted as data. Frames carry ids only;
 *   every frame merely marks a project dirty or asks for a resync, and
 *   the HTTP refetch is the truth.
 * - Live `activity` frames NEVER advance the activity cursor. On a
 *   subscribe acknowledgement and on `resync_required` the client first
 *   invalidates/refetches the board+list queries, then fetches activity
 *   with after_id=<cursor> and advances the cursor only to the maximum
 *   id returned by that fetch. Duplicates and gaps are tolerated.
 * - `activity` frames only mark the project dirty; dirty projects flush
 *   (invalidate) at most once per second, coalescing bursts.
 * - The WS ticket is minted per connect (single-use, 60s TTL upstream),
 *   kept in memory only, and never written to storage or logged.
 * - Reconnects use exponential backoff capped at 30s and re-mint a
 *   ticket every attempt. Close codes 4401/4403 are not special-cased:
 *   a fresh ticket fixes 4401 races, and the capped backoff keeps a
 *   persistent 4403 from hammering the server.
 */
export interface SocketLike {
  onopen: ((event: unknown) => void) | null;
  onmessage: ((event: { data: unknown }) => void) | null;
  onclose: ((event: { code?: number }) => void) | null;
  onerror: ((event: unknown) => void) | null;
  readonly readyState: number;
  send(data: string): void;
  close(code?: number, reason?: string): void;
}

export interface RealtimeDeps {
  mintTicket: () => Promise<TicketRead>;
  createSocket: (url: string) => SocketLike;
  invalidateProject: (projectId: number) => void | Promise<void>;
  fetchActivityAfter: (
    projectId: number,
    afterId: number,
    limit: number,
  ) => Promise<readonly { id: number }[]>;
  onError?: (error: unknown) => void;
}

export interface RealtimeOptions {
  /** Minimum spacing between dirty flushes (controller: at most 1/s). */
  dirtyFlushMs?: number;
  baseBackoffMs?: number;
  maxBackoffMs?: number;
  pingIntervalMs?: number;
  /** Activity page size for resync fetches. */
  activityPageSize?: number;
  /** Bound on pages fetched per resync; cursor keeps partial progress. */
  maxResyncPages?: number;
  now?: () => number;
}

const OPEN = 1;

function integerProjectId(frame: Record<string, unknown>): number | null {
  const value = frame.project_id;
  return typeof value === 'number' && Number.isInteger(value) ? value : null;
}

export class RealtimeClient {
  private readonly deps: RealtimeDeps;
  private readonly dirtyFlushMs: number;
  private readonly baseBackoffMs: number;
  private readonly maxBackoffMs: number;
  private readonly pingIntervalMs: number;
  private readonly activityPageSize: number;
  private readonly maxResyncPages: number;
  private readonly now: () => number;

  private socket: SocketLike | null = null;
  private projectId: number | null = null;
  private stopped = true;
  private connecting = false;
  private generation = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | undefined;
  private pingTimer: ReturnType<typeof setInterval> | undefined;
  private backoffAttempt = 0;

  private readonly cursors = new Map<number, number>();
  private readonly dirty = new Set<number>();
  private dirtyTimer: ReturnType<typeof setTimeout> | undefined;
  private lastFlushAt = 0;
  private readonly resyncChains = new Map<number, Promise<void>>();

  constructor(deps: RealtimeDeps, options: RealtimeOptions = {}) {
    this.deps = deps;
    this.dirtyFlushMs = options.dirtyFlushMs ?? POLLING_CONFIG.REALTIME_DIRTY_FLUSH_MS;
    this.baseBackoffMs = options.baseBackoffMs ?? POLLING_CONFIG.REALTIME_RECONNECT_BASE_MS;
    this.maxBackoffMs = options.maxBackoffMs ?? POLLING_CONFIG.REALTIME_RECONNECT_MAX_MS;
    this.pingIntervalMs = options.pingIntervalMs ?? POLLING_CONFIG.REALTIME_PING_MS;
    this.activityPageSize = options.activityPageSize ?? 100;
    this.maxResyncPages = options.maxResyncPages ?? 20;
    this.now = options.now ?? (() => Date.now());
  }

  getProjectId(): number | null {
    return this.projectId;
  }

  /** Activity cursor for a project (advanced only by resync fetches). */
  getCursor(projectId: number): number {
    return this.cursors.get(projectId) ?? 0;
  }

  async start(projectId: number): Promise<void> {
    this.stopped = false;
    this.projectId = projectId;
    await this.connect();
  }

  /** Switch the subscribed project, frame-wise when the socket is open. */
  setProject(projectId: number | null): void {
    if (projectId === this.projectId) return;
    const previous = this.projectId;
    this.projectId = projectId;
    if (previous !== null) this.sendFrame({ type: 'unsubscribe', project_id: previous });
    if (projectId !== null) this.sendFrame({ type: 'subscribe', project_id: projectId });
  }

  async stop(): Promise<void> {
    this.stopped = true;
    this.generation += 1;
    if (this.reconnectTimer !== undefined) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = undefined;
    }
    if (this.dirtyTimer !== undefined) {
      clearTimeout(this.dirtyTimer);
      this.dirtyTimer = undefined;
    }
    this.stopPing();
    this.dirty.clear();
    const socket = this.socket;
    this.socket = null;
    if (socket && socket.readyState === OPEN && this.projectId !== null) {
      try {
        socket.send(JSON.stringify({ type: 'unsubscribe', project_id: this.projectId }));
      } catch {
        // Socket is going away anyway.
      }
    }
    try {
      socket?.close();
    } catch {
      // Already closed.
    }
  }

  private async connect(): Promise<void> {
    if (this.stopped || this.connecting || this.projectId === null) return;
    this.connecting = true;
    const generation = ++this.generation;
    try {
      const { ticket } = await this.deps.mintTicket();
      if (this.stopped || generation !== this.generation) return;
      if (!ticket) throw new Error('WS ticket mint returned no ticket.');
      const socket = this.deps.createSocket(buildWebSocketUrl(ticket));
      this.socket = socket;
      socket.onopen = () => {
        this.backoffAttempt = 0;
        this.startPing();
        if (this.projectId !== null) {
          this.sendFrame({ type: 'subscribe', project_id: this.projectId });
        }
      };
      socket.onmessage = (event) => this.handleMessage(event?.data);
      socket.onclose = () => this.handleClose(socket);
      socket.onerror = () => {
        // A close event follows errors; reconnect is driven from there.
      };
    } catch (error) {
      this.deps.onError?.(error);
      this.scheduleReconnect();
    } finally {
      this.connecting = false;
    }
  }

  private handleClose(socket: SocketLike): void {
    if (this.socket === socket) this.socket = null;
    this.stopPing();
    if (this.stopped) return;
    this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    if (this.stopped || this.reconnectTimer !== undefined) return;
    const delay = Math.min(this.baseBackoffMs * 2 ** this.backoffAttempt, this.maxBackoffMs);
    this.backoffAttempt += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = undefined;
      void this.connect();
    }, delay);
  }

  private startPing(): void {
    this.stopPing();
    if (this.pingIntervalMs <= 0) return;
    this.pingTimer = setInterval(() => {
      this.sendFrame({ type: 'ping' });
    }, this.pingIntervalMs);
  }

  private stopPing(): void {
    if (this.pingTimer !== undefined) {
      clearInterval(this.pingTimer);
      this.pingTimer = undefined;
    }
  }

  private sendFrame(frame: Record<string, unknown>): void {
    const socket = this.socket;
    if (!socket || socket.readyState !== OPEN) return;
    try {
      socket.send(JSON.stringify(frame));
    } catch {
      // The close handler will drive reconnect.
    }
  }

  private handleMessage(data: unknown): void {
    if (typeof data !== 'string') return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(data);
    } catch {
      return;
    }
    if (parsed === null || typeof parsed !== 'object') return;
    const frame = parsed as Record<string, unknown>;
    const projectId = integerProjectId(frame);
    switch (frame.type) {
      case 'subscribed':
        if (projectId !== null) void this.resyncProject(projectId);
        break;
      case 'resync_required':
        if (projectId !== null) void this.resyncProject(projectId);
        break;
      case 'activity':
        // Ids only: mark dirty, never advance the cursor from a frame.
        if (projectId !== null) this.markDirty(projectId);
        break;
      default:
        // pong / unsubscribed / error and unknown frames carry no data
        // we act on.
        break;
    }
  }

  /**
   * Resync sequencing (ruling-strict): AWAIT the board/list invalidation
   * (its refetch completion) first, then page through activity fetches
   * after the cursor, advancing the cursor per page to that page's max
   * id, until a short page arrives or the page bound is hit. On bound
   * exhaustion the cursor stays at the last fetched max, so the next
   * resync continues where this one stopped. Serialised per project.
   */
  private resyncProject(projectId: number): Promise<void> {
    const previous = this.resyncChains.get(projectId) ?? Promise.resolve();
    const next = previous
      .then(async () => {
        await this.deps.invalidateProject(projectId);
        for (let page = 0; page < this.maxResyncPages; page += 1) {
          const items = await this.deps.fetchActivityAfter(
            projectId,
            this.getCursor(projectId),
            this.activityPageSize,
          );
          if (items.length === 0) break;
          let cursor = this.getCursor(projectId);
          for (const item of items) {
            if (Number.isInteger(item.id) && item.id > cursor) cursor = item.id;
          }
          this.cursors.set(projectId, cursor);
          if (items.length < this.activityPageSize) break;
        }
      })
      .catch((error: unknown) => {
        this.deps.onError?.(error);
      });
    this.resyncChains.set(projectId, next);
    return next;
  }

  private markDirty(projectId: number): void {
    this.dirty.add(projectId);
    if (this.dirtyTimer !== undefined) return;
    const elapsed = this.now() - this.lastFlushAt;
    const delay = Math.max(0, this.dirtyFlushMs - elapsed);
    if (delay === 0) {
      this.flushDirty();
      return;
    }
    this.dirtyTimer = setTimeout(() => {
      this.dirtyTimer = undefined;
      this.flushDirty();
    }, delay);
  }

  private flushDirty(): void {
    this.lastFlushAt = this.now();
    const projectIds = [...this.dirty];
    this.dirty.clear();
    for (const projectId of projectIds) {
      try {
        const result = this.deps.invalidateProject(projectId);
        if (result instanceof Promise) {
          result.catch((error: unknown) => this.deps.onError?.(error));
        }
      } catch (error) {
        this.deps.onError?.(error);
      }
    }
  }
}

export function createRealtimeClient(
  deps: RealtimeDeps,
  options?: RealtimeOptions,
): RealtimeClient {
  return new RealtimeClient(deps, options);
}

export function buildWebSocketUrl(
  ticket: string,
  loc: { protocol: string; host: string } = window.location,
): string {
  const scheme = loc.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${scheme}//${loc.host}/api/v1/ws?ticket=${encodeURIComponent(ticket)}`;
}

/** Mint a fresh single-use ticket (memory only; primed CSRF first). */
export async function mintWebSocketTicket(): Promise<TicketRead> {
  if (!document.cookie.includes(`${CSRF_COOKIE}=`)) {
    try {
      await apiGet('/auth/csrf');
    } catch {
      // Forgiving by design: the mint's own CSRF retry recovers, as in hooks.
    }
  }
  return apiPost<TicketRead>('/ws/tickets');
}

/**
 * Maintain the change stream for the project currently on screen.
 * Disconnects (unsubscribe + close) on project change/unmount; the
 * client re-mints a ticket and resubscribes on every reconnect.
 */
export function useProjectRealtime(projectId: number | null): void {
  const queryClient = useQueryClient();
  useEffect(() => {
    if (projectId === null) return;
    const client = createRealtimeClient({
      mintTicket: mintWebSocketTicket,
      createSocket: (url) => new WebSocket(url) as unknown as SocketLike,
      // Awaited: resync fetches activity only after these refetches
      // have completed (invalidateQueries resolves once matching active
      // queries have refetched), never merely initiated.
      invalidateProject: async (pid) => {
        await queryClient.invalidateQueries({ queryKey: boardColumnsQueryKey(pid) });
        await queryClient.invalidateQueries({ queryKey: projectTasksQueryKey(pid) });
        await queryClient.invalidateQueries({ queryKey: myTasksQueryKey(pid) });
        await queryClient.invalidateQueries({ queryKey: projectQueryKey(pid) });
        await queryClient.invalidateQueries({ queryKey: projectOverviewQueryKey(pid) });
        await queryClient.invalidateQueries({ queryKey: projectStatusUpdatesQueryKey(pid) });
        await queryClient.invalidateQueries({
          queryKey: statusUpdateCommentsPrefixQueryKey(pid),
        });
      },
      fetchActivityAfter: async (pid, afterId, limit) =>
        (await fetchProjectActivity(pid, afterId, limit)).items,
    });
    void client.start(projectId);
    return () => {
      void client.stop();
    };
  }, [projectId, queryClient]);
}

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createRealtimeClient, type RealtimeDeps, type SocketLike } from './realtime';

/** Hand-rolled fake socket: records frames, test drives open/message/close. */
class FakeSocket implements SocketLike {
  static instances: FakeSocket[] = [];
  readonly url: string;
  readonly sent: string[] = [];
  readyState = 0;
  onopen: ((event: unknown) => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code?: number }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(): void {
    this.readyState = 3;
    this.onclose?.({ code: 1000 });
  }

  open(): void {
    this.readyState = 1;
    this.onopen?.({});
  }

  receive(frame: unknown): void {
    this.onmessage?.({
      data: typeof frame === 'string' ? frame : JSON.stringify(frame),
    });
  }

  serverClose(code = 1006): void {
    this.readyState = 3;
    this.onclose?.({ code });
  }

  sentFrames(): Record<string, unknown>[] {
    return this.sent.map((raw) => JSON.parse(raw) as Record<string, unknown>);
  }
}

async function flushMicrotasks(): Promise<void> {
  for (let i = 0; i < 12; i += 1) await Promise.resolve();
}

describe('RealtimeClient', () => {
  let order: string[];
  let mintTicket: RealtimeDeps['mintTicket'];
  let invalidateProject: RealtimeDeps['invalidateProject'];
  let fetchActivityAfter: RealtimeDeps['fetchActivityAfter'];
  let ticketCounter: number;

  beforeEach(() => {
    vi.useFakeTimers();
    FakeSocket.instances = [];
    order = [];
    ticketCounter = 0;
    mintTicket = vi.fn(async () => {
      ticketCounter += 1;
      return { ticket: `ticket-${ticketCounter}`, expires_in: 60 };
    });
    invalidateProject = vi.fn(async (projectId: number) => {
      order.push(`invalidate:${projectId}`);
    });
    fetchActivityAfter = vi.fn(async (projectId: number, afterId: number) => {
      order.push(`fetch:${projectId}:${afterId}`);
      return [{ id: 5 }, { id: 9 }];
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  function makeClient(options: { activityPageSize?: number } = {}) {
    return createRealtimeClient(
      {
        mintTicket,
        createSocket: (url) => new FakeSocket(url) as SocketLike,
        invalidateProject,
        fetchActivityAfter,
      },
      { pingIntervalMs: 0, ...options },
    );
  }

  it('mints a ticket, connects, and subscribes the current project on open', async () => {
    const client = makeClient();
    await client.start(7);
    expect(mintTicket).toHaveBeenCalledTimes(1);
    const socket = FakeSocket.instances[0];
    expect(socket?.url).toContain('ticket=ticket-1');
    socket?.open();
    expect(socket?.sentFrames()).toContainEqual({ type: 'subscribe', project_id: 7 });
    await client.stop();
  });

  it('on subscribed: invalidates first, then advances cursor only from the activity fetch', async () => {
    const client = makeClient();
    await client.start(7);
    const socket = FakeSocket.instances[0];
    socket?.open();
    socket?.receive({ type: 'subscribed', project_id: 7 });
    await flushMicrotasks();
    expect(order).toEqual(['invalidate:7', 'fetch:7:0']);
    expect(client.getCursor(7)).toBe(9);
    await client.stop();
  });

  it('activity frames mark dirty (throttled flush) and never advance the cursor', async () => {
    const client = makeClient();
    await client.start(7);
    const socket = FakeSocket.instances[0];
    socket?.open();
    socket?.receive({ type: 'subscribed', project_id: 7 });
    await flushMicrotasks();
    expect(client.getCursor(7)).toBe(9);
    vi.clearAllMocks();
    order = [];

    socket?.receive({
      type: 'activity',
      project_id: 7,
      activity_id: 999,
      task_id: 1,
      verb: 'task.moved',
      at: '2026-03-10T00:00:00Z',
    });
    await flushMicrotasks();
    expect(invalidateProject).toHaveBeenCalledTimes(1);
    expect(fetchActivityAfter).not.toHaveBeenCalled();
    expect(client.getCursor(7)).toBe(9);

    // A second burst inside the flush window is coalesced to at most 1/s.
    socket?.receive({ type: 'activity', project_id: 7, activity_id: 1000 });
    socket?.receive({ type: 'activity', project_id: 7, activity_id: 1001 });
    await flushMicrotasks();
    expect(invalidateProject).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1000);
    expect(invalidateProject).toHaveBeenCalledTimes(2);
    expect(fetchActivityAfter).not.toHaveBeenCalled();
    expect(client.getCursor(7)).toBe(9);
    await client.stop();
  });

  it('on resync_required: invalidates first, then fetches after the cursor', async () => {
    const client = makeClient();
    await client.start(7);
    const socket = FakeSocket.instances[0];
    socket?.open();
    socket?.receive({ type: 'subscribed', project_id: 7 });
    await flushMicrotasks();
    order = [];
    socket?.receive({ type: 'resync_required', project_id: 7 });
    await flushMicrotasks();
    expect(order[0]).toBe('invalidate:7');
    expect(order).toContain('fetch:7:9');
    await client.stop();
  });

  it('reconnects with exponential backoff and re-mints the ticket each time', async () => {
    const client = makeClient();
    await client.start(7);
    const first = FakeSocket.instances[0];
    first?.open();
    first?.serverClose(1006);

    await vi.advanceTimersByTimeAsync(999);
    expect(FakeSocket.instances).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    await flushMicrotasks();
    expect(mintTicket).toHaveBeenCalledTimes(2);
    expect(FakeSocket.instances).toHaveLength(2);
    expect(FakeSocket.instances[1]?.url).toContain('ticket=ticket-2');
    expect(localStorage.length).toBe(0);

    // Second socket dies before opening: backoff doubles to 2000ms.
    FakeSocket.instances[1]?.serverClose(1006);
    await vi.advanceTimersByTimeAsync(1000);
    expect(FakeSocket.instances).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1000);
    await flushMicrotasks();
    expect(mintTicket).toHaveBeenCalledTimes(3);
    expect(FakeSocket.instances[2]?.url).toContain('ticket=ticket-3');
    await client.stop();
  });

  it('setProject sends unsubscribe for the old and subscribe for the new project', async () => {
    const client = makeClient();
    await client.start(7);
    const socket = FakeSocket.instances[0];
    socket?.open();
    client.setProject(8);
    expect(socket?.sentFrames()).toContainEqual({ type: 'unsubscribe', project_id: 7 });
    expect(socket?.sentFrames()).toContainEqual({ type: 'subscribe', project_id: 8 });
    expect(client.getProjectId()).toBe(8);
    await client.stop();
  });

  it('stop unsubscribes, closes, and never reconnects', async () => {
    const client = makeClient();
    await client.start(7);
    const socket = FakeSocket.instances[0];
    socket?.open();
    await client.stop();
    expect(socket?.sentFrames()).toContainEqual({ type: 'unsubscribe', project_id: 7 });
    await vi.advanceTimersByTimeAsync(120_000);
    await flushMicrotasks();
    expect(mintTicket).toHaveBeenCalledTimes(1);
    expect(FakeSocket.instances).toHaveLength(1);
  });

  it('ignores malformed frames and frames without an integer project_id', async () => {
    const client = makeClient();
    await client.start(7);
    const socket = FakeSocket.instances[0];
    socket?.open();
    socket?.receive('not json');
    socket?.receive({ type: 'activity' });
    socket?.receive({ type: 'activity', project_id: '7' });
    socket?.receive({ type: 'pong' });
    socket?.receive({ type: 'error', code: 'not_found', message: 'nope' });
    await flushMicrotasks();
    expect(invalidateProject).not.toHaveBeenCalled();
    expect(fetchActivityAfter).not.toHaveBeenCalled();
    await client.stop();
  });
  it('pages resync fetches until a short page, advancing the cursor per page', async () => {
    const pages: Record<number, { id: number }[]> = {
      0: [{ id: 1 }, { id: 2 }],
      2: [{ id: 3 }],
    };
    fetchActivityAfter = vi.fn(async (_projectId: number, afterId: number) => pages[afterId] ?? []);
    const client = makeClient({ activityPageSize: 2 });
    await client.start(7);
    const socket = FakeSocket.instances[0];
    socket?.open();
    socket?.receive({ type: 'subscribed', project_id: 7 });
    await flushMicrotasks();
    expect(fetchActivityAfter).toHaveBeenCalledTimes(2);
    expect(fetchActivityAfter).toHaveBeenNthCalledWith(1, 7, 0, 2);
    expect(fetchActivityAfter).toHaveBeenNthCalledWith(2, 7, 2, 2);
    expect(client.getCursor(7)).toBe(3);
    await client.stop();
  });

  it('awaits invalidation completion before fetching activity on resync', async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    invalidateProject = vi.fn(async (projectId: number) => {
      order.push(`invalidate-start:${projectId}`);
      await gate;
      order.push(`invalidate-done:${projectId}`);
    });
    fetchActivityAfter = vi.fn(async (projectId: number, afterId: number) => {
      order.push(`fetch:${projectId}:${afterId}`);
      return [{ id: 5 }];
    });
    const client = makeClient();
    await client.start(7);
    const socket = FakeSocket.instances[0];
    socket?.open();
    socket?.receive({ type: 'subscribed', project_id: 7 });
    await flushMicrotasks();
    expect(order).toEqual(['invalidate-start:7']);
    expect(fetchActivityAfter).not.toHaveBeenCalled();
    release();
    await flushMicrotasks();
    expect(order).toEqual(['invalidate-start:7', 'invalidate-done:7', 'fetch:7:0']);
    expect(client.getCursor(7)).toBe(5);
    await client.stop();
  });
});

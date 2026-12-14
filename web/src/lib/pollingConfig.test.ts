import { describe, expect, it } from 'vitest';
import { POLLING_CONFIG } from './pollingConfig';

/**
 * The cadence move (F6) is location-only: these pins fail if a value
 * changes, so a cadence change can never slip in disguised as a refactor.
 */
describe('POLLING_CONFIG', () => {
  it('keeps the realtime cadence values unchanged', () => {
    expect(POLLING_CONFIG).toEqual({
      REALTIME_DIRTY_FLUSH_MS: 1000,
      REALTIME_RECONNECT_BASE_MS: 1000,
      REALTIME_RECONNECT_MAX_MS: 30_000,
      REALTIME_PING_MS: 45_000,
    });
  });
});

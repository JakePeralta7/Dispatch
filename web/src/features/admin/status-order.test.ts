import { describe, expect, it } from 'vitest';
import { statusMovePayload } from './status-order';

const THREE = [{ id: 10 }, { id: 20 }, { id: 30 }];

describe('statusMovePayload', () => {
  it('moves a middle status up with a single before anchor', () => {
    expect(statusMovePayload(THREE, 1, 'up')).toEqual({ before_status_id: 10 });
    expect(statusMovePayload(THREE, 2, 'up')).toEqual({ before_status_id: 20 });
  });

  it('moves a middle status down with a single after anchor', () => {
    expect(statusMovePayload(THREE, 1, 'down')).toEqual({ after_status_id: 30 });
    expect(statusMovePayload(THREE, 0, 'down')).toEqual({ after_status_id: 20 });
  });

  it('returns no payload at the edges (buttons are disabled)', () => {
    expect(statusMovePayload(THREE, 0, 'up')).toBeNull();
    expect(statusMovePayload(THREE, 2, 'down')).toBeNull();
  });

  it('reorders two statuses in both directions', () => {
    const two = [{ id: 10 }, { id: 20 }];
    expect(statusMovePayload(two, 1, 'up')).toEqual({ before_status_id: 10 });
    expect(statusMovePayload(two, 0, 'down')).toEqual({ after_status_id: 20 });
  });

  it('has nothing to do with a single status or an out-of-range index', () => {
    expect(statusMovePayload([{ id: 10 }], 0, 'up')).toBeNull();
    expect(statusMovePayload([{ id: 10 }], 0, 'down')).toBeNull();
    expect(statusMovePayload(THREE, -1, 'up')).toBeNull();
    expect(statusMovePayload(THREE, 3, 'down')).toBeNull();
  });

  it('never sends both anchors or a null anchor', () => {
    for (let index = 0; index < THREE.length; index += 1) {
      for (const direction of ['up', 'down'] as const) {
        const payload = statusMovePayload(THREE, index, direction);
        if (payload === null) continue;
        const keys = Object.keys(payload);
        expect(keys).toHaveLength(1);
        expect(Object.values(payload).every((value) => typeof value === 'number')).toBe(true);
      }
    }
  });
});

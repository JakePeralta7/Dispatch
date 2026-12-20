import { describe, expect, it } from 'vitest';
import type { BulkTaskItemResult, BulkTaskResult } from '../../api/hooks';
import {
  buildUndoPayload,
  bulkFailureDetail,
  bulkOutcomeMessage,
  failedTaskIds,
  summarizeBulk,
} from './bulk';

function item(overrides: Partial<BulkTaskItemResult>): BulkTaskItemResult {
  return {
    task_id: 1,
    outcome: 'success',
    code: null,
    message: null,
    task: null,
    current_version: null,
    undo: null,
    ...overrides,
  } as BulkTaskItemResult;
}

function result(results: BulkTaskItemResult[]): BulkTaskResult {
  return {
    operation: 'update',
    results,
    succeeded: results.filter((entry) => entry.outcome === 'success').length,
    conflicts: results.filter((entry) => entry.outcome === 'conflict').length,
    failed: results.filter((entry) => entry.outcome === 'error').length,
  };
}

describe('bulk helpers', () => {
  it('summarizes every outcome without hiding failures', () => {
    const body = result([
      item({ task_id: 1 }),
      item({ task_id: 2, outcome: 'conflict', code: 'version_conflict' }),
      item({ task_id: 3, outcome: 'error', code: 'not_found' }),
    ]);
    expect(summarizeBulk(body)).toEqual({ total: 3, succeeded: 1, conflicts: 1, failed: 1 });
    expect(bulkOutcomeMessage(body, 'updated')).toBe(
      '1 of 3 tasks updated; 1 conflicted and 1 failed.',
    );
    expect(failedTaskIds(body)).toEqual([2, 3]);
  });

  it('reads all-success and all-failure results plainly', () => {
    expect(bulkOutcomeMessage(result([item({}), item({ task_id: 2 })]), 'deleted')).toBe(
      '2 tasks deleted.',
    );
    expect(bulkOutcomeMessage(result([item({})]), 'moved')).toBe('1 task moved.');
    expect(
      bulkOutcomeMessage(
        result([item({ outcome: 'conflict' }), item({ task_id: 2, outcome: 'error' })]),
        'updated',
      ),
    ).toBe('No tasks updated: 1 conflicted, 1 failed.');
  });

  it('rebuilds one update undo request with per-item versions and fields', () => {
    const body = result([
      item({
        task_id: 1,
        undo: { operation: 'update', task_id: 1, expected_version: 4, fields: { status_id: 10 } },
      }),
      item({
        task_id: 2,
        undo: { operation: 'update', task_id: 2, expected_version: 7, fields: { status_id: 20 } },
      }),
      item({ task_id: 3, outcome: 'conflict' }),
    ]);
    expect(buildUndoPayload(body)).toEqual({
      operation: 'update',
      items: [
        { task_id: 1, expected_version: 4, fields: { status_id: 10 } },
        { task_id: 2, expected_version: 7, fields: { status_id: 20 } },
      ],
    });
  });

  it('maps delete/restore undo descriptors to the inverse operation', () => {
    expect(
      buildUndoPayload(
        result([
          item({ task_id: 1, undo: { operation: 'restore', task_id: 1 } }),
          item({ task_id: 2, undo: { operation: 'restore', task_id: 2 } }),
        ]),
      ),
    ).toEqual({ operation: 'restore', items: [{ task_id: 1 }, { task_id: 2 }] });
    expect(buildUndoPayload(result([item({ undo: { operation: 'delete', task_id: 1 } })]))).toEqual(
      { operation: 'delete', items: [{ task_id: 1 }] },
    );
  });

  it('drops no-op update undos instead of sending a no_fields request', () => {
    expect(
      buildUndoPayload(
        result([
          item({
            task_id: 1,
            undo: { operation: 'update', task_id: 1, expected_version: 4, fields: null },
          }),
          item({
            task_id: 2,
            undo: { operation: 'update', task_id: 2, expected_version: 5, fields: {} },
          }),
        ]),
      ),
    ).toBeNull();
    expect(
      buildUndoPayload(
        result([
          item({
            task_id: 1,
            undo: { operation: 'update', task_id: 1, expected_version: 4, fields: null },
          }),
          item({
            task_id: 2,
            undo: {
              operation: 'update',
              task_id: 2,
              expected_version: 5,
              fields: { priority: 'none' },
            },
          }),
        ]),
      ),
    ).toEqual({
      operation: 'update',
      items: [{ task_id: 2, expected_version: 5, fields: { priority: 'none' } }],
    });
  });

  it('carries expected_version into delete/restore undo items', () => {
    expect(
      buildUndoPayload(
        result([item({ undo: { operation: 'delete', task_id: 1, expected_version: 3 } })]),
      ),
    ).toEqual({ operation: 'delete', items: [{ task_id: 1, expected_version: 3 }] });
    expect(
      buildUndoPayload(
        result([item({ undo: { operation: 'restore', task_id: 1, expected_version: 9 } })]),
      ),
    ).toEqual({ operation: 'restore', items: [{ task_id: 1, expected_version: 9 }] });
  });

  it('names failed items for the toast detail', () => {
    const body = result([
      item({ task_id: 1 }),
      item({ task_id: 2, outcome: 'conflict', code: 'version_conflict' }),
      item({ task_id: 3, outcome: 'error', code: 'not_found' }),
    ]);
    expect(
      bulkFailureDetail(
        body,
        new Map([
          [1, 'DSP-1'],
          [2, 'DSP-2'],
        ]),
      ),
    ).toBe('DSP-2: version_conflict, #3: not_found');
    expect(bulkFailureDetail(result([item({})]), new Map())).toBeNull();
  });

  it('offers no single undo when nothing succeeded or operations mix', () => {
    expect(buildUndoPayload(result([item({ outcome: 'conflict' })]))).toBeNull();
    expect(
      buildUndoPayload(
        result([
          item({
            undo: {
              operation: 'update',
              task_id: 1,
              expected_version: 2,
              fields: { priority: 'none' },
            },
          }),
          item({ task_id: 2, undo: { operation: 'restore', task_id: 2 } }),
        ]),
      ),
    ).toBeNull();
  });
});

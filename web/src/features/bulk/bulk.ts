/**
 * Bulk-operation helpers: outcome summaries, honest partial-result
 * messages and the undo payload rebuilt from the server's per-item undo
 * descriptors (no client-side state beyond the toast action).
 */
import type {
  BulkTaskItemResult,
  BulkTaskOperationPayload,
  BulkTaskResult,
  BulkTaskUndo,
} from '../../api/hooks';

export interface BulkOutcomeSummary {
  total: number;
  succeeded: number;
  conflicts: number;
  failed: number;
}

export function summarizeBulk(result: BulkTaskResult): BulkOutcomeSummary {
  return {
    total: result.results.length,
    succeeded: result.succeeded,
    conflicts: result.conflicts,
    failed: result.failed,
  };
}

/**
 * A message that never claims more than the server did: all-success reads
 * as one sentence, a mixed result names every outcome.
 */
export function bulkOutcomeMessage(result: BulkTaskResult, verb: string): string {
  const summary = summarizeBulk(result);
  if (summary.total === 0) return 'No tasks were selected.';
  if (summary.succeeded === summary.total) {
    return summary.total === 1 ? '1 task ' + verb + '.' : summary.total + ' tasks ' + verb + '.';
  }
  if (summary.succeeded === 0) {
    return (
      'No tasks ' + verb + ': ' + summary.conflicts + ' conflicted, ' + summary.failed + ' failed.'
    );
  }
  return (
    summary.succeeded +
    ' of ' +
    summary.total +
    ' tasks ' +
    verb +
    '; ' +
    summary.conflicts +
    ' conflicted and ' +
    summary.failed +
    ' failed.'
  );
}

function undoDescriptor(result: BulkTaskItemResult): BulkTaskUndo | null {
  return result.outcome === 'success' && result.undo ? result.undo : null;
}

/**
 * Rebuild the inverse request from successful items, or null when there
 * is nothing to undo or the undo descriptors mix operations (then the
 * caller offers no single Undo action).
 */
export function buildUndoPayload(result: BulkTaskResult): BulkTaskOperationPayload | null {
  const undos = result.results
    .map(undoDescriptor)
    .filter((undo): undo is BulkTaskUndo => undo !== null);
  if (undos.length === 0) return null;
  const operation = undos[0]?.operation;
  if (!undos.every((undo) => undo.operation === operation)) return null;
  if (operation === 'update') {
    return {
      operation: 'update',
      items: undos.map((undo) => ({
        task_id: undo.task_id,
        expected_version: undo.expected_version ?? null,
        fields: undo.fields ?? null,
      })),
    };
  }
  if (operation === 'restore') {
    return { operation: 'restore', items: undos.map((undo) => ({ task_id: undo.task_id })) };
  }
  return { operation: 'delete', items: undos.map((undo) => ({ task_id: undo.task_id })) };
}

/** Items that did not succeed, so the UI can keep them selected. */
export function failedTaskIds(result: BulkTaskResult): number[] {
  return result.results.filter((item) => item.outcome !== 'success').map((item) => item.task_id);
}

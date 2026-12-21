/**
 * Offline changes panel: every queued write with its state, the failure
 * reason, and the actions that make sense for it.
 *
 * Conflict resolution never overwrites blindly: "Use latest version" fetches
 * the task's current version and rebases the stored body on it; the user can
 * also open the task to reconcile by hand, retry a transient failure, or
 * cancel the operation outright.
 */
import { Badge, Button, Dialog, EmptyState } from '@ui';
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { ApiError, apiGet } from '../../api/client';
import type { TaskDetailRead } from '../../api/types';
import { formatDateTime } from '../../features/shared/dates';
import { queuedLabelForStatus } from '../../lib/offline/queue';
import {
  cancelOfflineOperation,
  requestQueueSync,
  resolveOfflineConflict,
  retryOfflineOperation,
  useOfflineQueue,
  useOfflineQueueInstance,
} from '../../lib/offline/queueClient';
import type { QueuedOperation, QueueOperationStatus } from '../../lib/offline/types';

const STATUS_VARIANT: Record<
  QueueOperationStatus,
  'neutral' | 'info' | 'success' | 'warning' | 'danger'
> = {
  pending: 'neutral',
  syncing: 'info',
  synced: 'success',
  failed: 'danger',
  conflict: 'warning',
};

export interface SyncQueuePanelProps {
  onClose: () => void;
}

export function SyncQueuePanel({ onClose }: SyncQueuePanelProps) {
  const queue = useOfflineQueueInstance();
  const snapshot = useOfflineQueue();
  const navigate = useNavigate();
  const [busyId, setBusyId] = useState<string | null>(null);
  const operations = [...snapshot.operations].sort((a, b) => b.createdAt - a.createdAt);

  const withBusy = async (operation: QueuedOperation, action: () => Promise<void>) => {
    setBusyId(operation.id);
    try {
      await action();
    } finally {
      setBusyId(null);
    }
  };

  const handleRetry = (operation: QueuedOperation) =>
    withBusy(operation, async () => {
      if (await retryOfflineOperation(queue, operation.id)) await requestQueueSync(queue);
    });

  const handleCancel = (operation: QueuedOperation) =>
    withBusy(operation, async () => {
      await cancelOfflineOperation(queue, operation.id);
    });

  const handleUseLatest = (operation: QueuedOperation) =>
    withBusy(operation, async () => {
      if (operation.taskId === null) return;
      try {
        const latest = await apiGet<TaskDetailRead>(`/tasks/${operation.taskId}`);
        if (await resolveOfflineConflict(queue, operation.id, latest.version)) {
          await requestQueueSync(queue);
        }
      } catch (error) {
        toast.error(
          error instanceof ApiError
            ? error.message
            : 'Could not load the latest task version. Retry once you are online.',
        );
      }
    });

  const handleOpenTask = (operation: QueuedOperation) => {
    if (operation.projectId === null || operation.taskId === null) return;
    navigate(`/projects/${operation.projectId}?task=${operation.taskId}`);
    onClose();
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title="Offline changes"
      description="Writes saved on this device. They replay in order when you reconnect; conflicts are never overwritten silently."
      maxWidth="max-w-2xl"
    >
      {operations.length === 0 ? (
        <EmptyState
          title="Nothing queued"
          description="Changes you make while offline will appear here with their sync state."
        />
      ) : (
        <ul className="space-y-3" aria-label="Queued changes">
          {operations.map((operation) => {
            const busy = busyId === operation.id;
            const finished = operation.status === 'synced';
            return (
              <li key={operation.id} className="space-y-2 rounded-md border border-border p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={STATUS_VARIANT[operation.status]}>
                    {queuedLabelForStatus(operation.status)}
                  </Badge>
                  <span className="font-medium text-fg">{operation.label}</span>
                  <span className="ms-auto text-caption text-fg-muted">
                    {formatDateTime(new Date(operation.updatedAt).toISOString())}
                  </span>
                </div>
                {operation.lastError ? (
                  <p className="text-small text-danger-700">{operation.lastError}</p>
                ) : null}
                {operation.status === 'pending' && operation.nextAttemptAt !== undefined ? (
                  <p className="text-small text-fg-muted">Will retry automatically.</p>
                ) : null}
                {operation.conflict ? (
                  <div className="rounded-md bg-bg-muted p-2 text-small text-fg">
                    <p className="font-medium">This change conflicts with a newer task version.</p>
                    <p className="text-fg-muted">
                      {operation.conflict.currentVersion === undefined
                        ? 'Your edit was based on an older version of the task.'
                        : `Your edit was based on an older version; the task is now at version ${operation.conflict.currentVersion}.`}
                    </p>
                  </div>
                ) : null}
                <div className="flex flex-wrap gap-2">
                  {operation.status === 'failed' || operation.status === 'pending' ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="touch-target"
                      loading={busy}
                      onClick={() => void handleRetry(operation)}
                    >
                      Retry
                    </Button>
                  ) : null}
                  {operation.status === 'conflict' && operation.taskId !== null ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="touch-target"
                      loading={busy}
                      onClick={() => void handleUseLatest(operation)}
                    >
                      Use latest version
                    </Button>
                  ) : null}
                  {operation.taskId !== null && operation.projectId !== null ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="touch-target"
                      onClick={() => handleOpenTask(operation)}
                    >
                      Open task
                    </Button>
                  ) : null}
                  {!finished && operation.status !== 'syncing' ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="touch-target"
                      loading={busy}
                      onClick={() => void handleCancel(operation)}
                    >
                      Cancel
                    </Button>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Dialog>
  );
}

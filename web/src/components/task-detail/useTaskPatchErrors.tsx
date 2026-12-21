/**
 * Shared 409 handling for task patches: the version-conflict message and the
 * blocked-transition acknowledgement dialog. Owning the two pieces of state
 * here keeps the TaskDetail shell within its line/state budgets.
 */
import { Button, Dialog } from '@ui';
import { useState } from 'react';
import { toast } from 'sonner';
import { ApiError } from '../../api/client';
import type { TaskPatchPayload } from '../../api/hooks';

interface BlockedRetry {
  taskId: number;
  partial: TaskPatchPayload;
  message: string;
}

export interface TaskPatchErrorsOptions {
  /** Run one patch for *taskId*; the promise settles when the request does. */
  patch: (taskId: number, payload: TaskPatchPayload) => Promise<unknown>;
  /** Version to resend with a retry (the item's own, else the open task's). */
  version: (partial: TaskPatchPayload) => number | undefined;
}

export function useTaskPatchErrors({ patch, version }: TaskPatchErrorsOptions) {
  const [conflictMessage, setConflictMessage] = useState<string | null>(null);
  const [blockedRetry, setBlockedRetry] = useState<BlockedRetry | null>(null);
  const [retrying, setRetrying] = useState(false);

  const clearConflict = () => setConflictMessage(null);

  const handleError = (
    error: unknown,
    fallback: string,
    partial?: TaskPatchPayload,
    taskId?: number,
  ) => {
    if (
      error instanceof ApiError &&
      error.code === 'task_blocked_warning' &&
      partial !== undefined &&
      taskId !== undefined
    ) {
      setBlockedRetry({ taskId, partial, message: error.message });
      return;
    }
    if (error instanceof ApiError && error.code === 'task_blocked') {
      // The hard policy has no override: surface the server message only.
      toast.error(error.message);
      return;
    }
    if (error instanceof ApiError && (error.status === 409 || error.code === 'version_conflict')) {
      setConflictMessage(
        error.message || 'This task changed on the server. Reload to see the latest version.',
      );
      return;
    }
    toast.error(error instanceof Error ? error.message : fallback);
  };

  const retryBlocked = () => {
    const pending = blockedRetry;
    const currentVersion = pending === null ? undefined : version(pending.partial);
    if (pending === null || currentVersion === undefined) return;
    setBlockedRetry(null);
    setRetrying(true);
    // Reset on BOTH outcomes: a successful acknowledgement used to leave
    // retrying=true, which disabled Cancel in the next blocked dialog.
    void patch(pending.taskId, {
      ...pending.partial,
      acknowledge_blockers: true,
      version: currentVersion,
    })
      .catch((error) => handleError(error, 'Could not save the task.'))
      .finally(() => setRetrying(false));
  };

  const blockedDialog =
    blockedRetry === null ? null : (
      <Dialog
        open
        onOpenChange={(open) => {
          if (!open && !retrying) setBlockedRetry(null);
        }}
        title="This task is blocked"
        description={blockedRetry.message}
      >
        <div className="flex justify-end gap-2">
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            disabled={retrying}
            onClick={() => {
              setBlockedRetry(null);
              setRetrying(false);
            }}
          >
            Cancel
          </Button>
          <Button type="button" className="touch-target" loading={retrying} onClick={retryBlocked}>
            Start anyway
          </Button>
        </div>
      </Dialog>
    );

  return { handleError, conflictMessage, clearConflict, blockedDialog, retrying };
}

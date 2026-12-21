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
  partial: TaskPatchPayload;
  message: string;
}

export interface TaskPatchErrorsOptions {
  /** Run one patch with the given error callback (wired to the mutation). */
  patch: (payload: TaskPatchPayload, onError: (error: unknown) => void) => void;
  /** Current task version at retry time (undefined while the detail loads). */
  version: () => number | undefined;
}

export function useTaskPatchErrors({ patch, version }: TaskPatchErrorsOptions) {
  const [conflictMessage, setConflictMessage] = useState<string | null>(null);
  const [blockedRetry, setBlockedRetry] = useState<BlockedRetry | null>(null);
  const [retrying, setRetrying] = useState(false);

  const clearConflict = () => setConflictMessage(null);

  const handleError = (error: unknown, fallback: string, partial?: TaskPatchPayload) => {
    if (
      error instanceof ApiError &&
      error.code === 'task_blocked_warning' &&
      partial !== undefined
    ) {
      setBlockedRetry({ partial, message: error.message });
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
    const currentVersion = version();
    if (pending === null || currentVersion === undefined) return;
    setBlockedRetry(null);
    setRetrying(true);
    patch({ ...pending.partial, acknowledge_blockers: true, version: currentVersion }, (error) => {
      setRetrying(false);
      handleError(error, 'Could not save the task.');
    });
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
            onClick={() => setBlockedRetry(null)}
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

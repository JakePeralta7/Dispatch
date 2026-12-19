/**
 * Discard-confirmation state for the TaskDetail shell: closing or reloading
 * with unsaved drafts asks first; otherwise the action runs immediately.
 * Returning the dialogs as an element keeps this state out of the shell.
 */
import { ConfirmDialog } from '@ui';
import { type ReactNode, useState } from 'react';

export interface TaskDetailConfirmations {
  /** Close request from the slideover: confirm when drafts are dirty. */
  requestClose: () => void;
  /** Reload request from the conflict panel: confirm when drafts are dirty. */
  requestReload: () => void;
  dialogs: ReactNode;
}

export function useTaskDetailConfirmations(args: {
  anyDirty: boolean;
  onClose: () => void;
  onReload: () => Promise<void> | void;
}): TaskDetailConfirmations {
  const [reloadConfirmOpen, setReloadConfirmOpen] = useState(false);
  const [closeConfirmOpen, setCloseConfirmOpen] = useState(false);

  const requestReload = () => {
    if (args.anyDirty) setReloadConfirmOpen(true);
    else void args.onReload();
  };

  const requestClose = () => {
    if (args.anyDirty) setCloseConfirmOpen(true);
    else args.onClose();
  };

  const dialogs = (
    <>
      <ConfirmDialog
        open={reloadConfirmOpen}
        title="Discard local changes?"
        description="This task changed on the server. Reloading will discard your unsaved edits and load the latest version."
        confirmLabel="Discard and reload"
        cancelLabel="Keep editing"
        variant="primary"
        onConfirm={() => {
          setReloadConfirmOpen(false);
          void args.onReload();
        }}
        onOpenChange={(open) => {
          if (!open) setReloadConfirmOpen(false);
        }}
      />
      <ConfirmDialog
        open={closeConfirmOpen}
        title="Discard unsaved changes?"
        description="You have unsaved edits on this task. Closing will discard them."
        confirmLabel="Discard changes"
        cancelLabel="Keep editing"
        variant="primary"
        onConfirm={() => {
          setCloseConfirmOpen(false);
          args.onClose();
        }}
        onOpenChange={(open) => {
          if (!open) setCloseConfirmOpen(false);
        }}
      />
    </>
  );

  return { requestClose, requestReload, dialogs };
}

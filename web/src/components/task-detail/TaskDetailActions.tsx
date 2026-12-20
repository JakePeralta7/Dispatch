/**
 * Duplicate/delete controls for the open task. The mutations, toasts and
 * undo live in the project page (this stays presentational); delete asks
 * for confirmation because it removes the task from every view.
 */
import { Button, ConfirmDialog } from '@ui';
import { Copy, Trash2 } from 'lucide-react';
import { useState } from 'react';
import type { TaskDetailRead } from '../../api/hooks';

export interface TaskDetailActionsProps {
  task: TaskDetailRead;
  readOnly: boolean;
  deleting: boolean;
  duplicating: boolean;
  onDelete: () => void;
  onDuplicate: () => void;
}

export function TaskDetailActions({
  task,
  readOnly,
  deleting,
  duplicating,
  onDelete,
  onDuplicate,
}: TaskDetailActionsProps) {
  const [deleteOpen, setDeleteOpen] = useState(false);
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button
        type="button"
        size="sm"
        variant="secondary"
        disabled={readOnly}
        loading={duplicating}
        onClick={onDuplicate}
      >
        <Copy size={16} aria-hidden="true" />
        Duplicate
      </Button>
      <Button
        type="button"
        size="sm"
        variant="danger"
        disabled={readOnly}
        loading={deleting}
        onClick={() => setDeleteOpen(true)}
      >
        <Trash2 size={16} aria-hidden="true" />
        Delete
      </Button>
      <ConfirmDialog
        open={deleteOpen}
        title={'Delete ' + task.key + '?'}
        description="The task is soft-deleted; Undo in the toast (or the restore API) brings it back."
        confirmLabel="Delete task"
        variant="danger"
        loading={deleting}
        onConfirm={() => {
          setDeleteOpen(false);
          onDelete();
        }}
        onOpenChange={setDeleteOpen}
      />
    </div>
  );
}

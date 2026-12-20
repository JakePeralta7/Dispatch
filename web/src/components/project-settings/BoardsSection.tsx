import { Alert, Badge, Button, Card, ConfirmDialog, Dialog, FormField, Switch } from '@ui';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type BoardRead,
  type ProjectRead,
  useCreateBoard,
  useDeleteBoard,
  useProjectBoards,
  useUpdateBoard,
} from '../../api/hooks';
import { assignableRoles } from '../../features/admin/roles';

interface BoardDialogProps {
  projectId: number;
  board?: BoardRead;
  onClose: () => void;
}

function BoardDialog({ projectId, board, onClose }: BoardDialogProps) {
  const createBoard = useCreateBoard();
  const updateBoard = useUpdateBoard();
  const editing = board !== undefined;
  const [name, setName] = useState(board?.name ?? '');
  const [isDefault, setIsDefault] = useState(board?.is_default ?? false);
  const [error, setError] = useState<string | null>(null);
  const pending = createBoard.isPending || updateBoard.isPending;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (name.trim() === '' || pending) return;
    setError(null);
    try {
      if (editing) {
        const payload: { name: string; is_default?: boolean } = { name: name.trim() };
        if (isDefault !== board.is_default) payload.is_default = isDefault;
        await updateBoard.mutateAsync({ projectId, boardId: board.id, payload });
        toast.success('Board updated');
      } else {
        await createBoard.mutateAsync({
          projectId,
          payload: { name: name.trim(), is_default: isDefault },
        });
        toast.success('Board created');
      }
      onClose();
    } catch (cause) {
      setError(errorMessage(cause, 'Could not save the board.'));
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title={editing ? `Rename ${board.name}` : 'New board'}
      description="Boards are kanban containers over the same project statuses."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error !== null ? (
          <Alert variant="error" role="alert">
            {error}
          </Alert>
        ) : null}
        <FormField
          id="board-name"
          label="Name"
          value={name}
          onChange={(value) => {
            setName(value);
            setError(null);
          }}
          required
        />
        <div className="flex items-center gap-3">
          <Switch
            id="board-is-default"
            checked={isDefault}
            onCheckedChange={setIsDefault}
            disabled={board?.is_default === true}
            aria-label="Default board"
          />
          <label htmlFor="board-is-default" className="text-sm text-fg">
            Default board
          </label>
        </div>
        {board?.is_default === true ? (
          <p className="text-caption text-fg-faint">
            This is already the default. Make another board the default instead.
          </p>
        ) : null}
        <div className="flex justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            onClick={onClose}
            disabled={pending}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            className="touch-target"
            disabled={name.trim() === ''}
            loading={pending}
          >
            {editing ? 'Save board' : 'Create board'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** Board administration: list, create, rename, set default and delete. */
export function BoardsSection({ project }: { project: ProjectRead }) {
  const boards = useProjectBoards(project.id);
  const updateBoard = useUpdateBoard();
  const deleteBoard = useDeleteBoard();
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<BoardRead | null>(null);
  const [deleting, setDeleting] = useState<BoardRead | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const canManage = assignableRoles(project.role).length > 0;
  const items = boards.data?.items ?? [];

  const makeDefault = (board: BoardRead) => {
    updateBoard.mutate(
      { projectId: project.id, boardId: board.id, payload: { is_default: true } },
      {
        onSuccess: () => toast.success(`${board.name} is now the default board`),
        onError: (cause) => toast.error(errorMessage(cause, 'Could not change the default board.')),
      },
    );
  };

  const handleDelete = () => {
    if (deleting === null) return;
    setDeleteError(null);
    deleteBoard.mutate(
      { projectId: project.id, boardId: deleting.id },
      {
        onSuccess: () => {
          toast.success(`${deleting.name} deleted`);
          setDeleting(null);
        },
        onError: (cause) => setDeleteError(errorMessage(cause, 'Could not delete the board.')),
      },
    );
  };

  return (
    <Card className="space-y-4 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="boards-heading" className="text-lg font-semibold text-fg">
            Boards
          </h2>
          <p className="text-sm text-fg-muted">
            Each board shows this project's statuses as columns. One board is the default.
          </p>
        </div>
        {canManage ? (
          <Button type="button" className="touch-target" onClick={() => setCreating(true)}>
            New board
          </Button>
        ) : null}
      </div>
      {!canManage ? (
        <Alert variant="info" role="status">
          Only project admins and owners can manage boards.
        </Alert>
      ) : null}
      {boards.isLoading ? (
        <p className="text-sm text-fg-muted">Loading boards…</p>
      ) : boards.isError ? (
        <Alert variant="error" role="alert">
          {errorMessage(boards.error, 'Could not load the boards.')}{' '}
          <Button type="button" size="sm" variant="secondary" onClick={() => void boards.refetch()}>
            Retry
          </Button>
        </Alert>
      ) : items.length === 0 ? (
        <p className="text-sm text-fg-muted">No boards yet.</p>
      ) : (
        <ul
          className="divide-y divide-border rounded-lg border border-border"
          aria-labelledby="boards-heading"
        >
          {items.map((board) => (
            <li key={board.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-fg">{board.name}</span>
                  {board.is_default ? <Badge variant="info">Default</Badge> : null}
                </span>
              </span>
              {canManage ? (
                <span className="flex flex-wrap items-center gap-1">
                  {!board.is_default ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="touch-target"
                      aria-label={`Make ${board.name} the default`}
                      disabled={updateBoard.isPending}
                      onClick={() => makeDefault(board)}
                    >
                      Make default
                    </Button>
                  ) : null}
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    className="touch-target"
                    aria-label={`Rename ${board.name}`}
                    onClick={() => setEditing(board)}
                  >
                    Rename
                  </Button>
                  <Button
                    type="button"
                    variant="danger-outline"
                    size="sm"
                    className="touch-target"
                    aria-label={`Delete ${board.name}`}
                    onClick={() => {
                      setDeleteError(null);
                      setDeleting(board);
                    }}
                  >
                    Delete
                  </Button>
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {creating ? <BoardDialog projectId={project.id} onClose={() => setCreating(false)} /> : null}
      {editing ? (
        <BoardDialog
          key={editing.id}
          projectId={project.id}
          board={editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
      {deleting ? (
        <ConfirmDialog
          open
          title={`Delete ${deleting.name}?`}
          description="A project must keep at least one board, and a board that still owns tasks cannot be deleted."
          confirmLabel="Delete board"
          variant="danger"
          loading={deleteBoard.isPending}
          error={
            deleteError !== null ? (
              <Alert variant="error" role="alert">
                {deleteError}
              </Alert>
            ) : undefined
          }
          onConfirm={handleDelete}
          onCancel={() => setDeleting(null)}
        />
      ) : null}
    </Card>
  );
}

import {
  Alert,
  Badge,
  Button,
  Card,
  ConfirmDialog,
  Dialog,
  FormField,
  SelectField,
  Switch,
} from '@ui';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type ProjectRead,
  type StatusCategory,
  type StatusRead,
  useCreateStatus,
  useDeleteStatus,
  useProjectStatuses,
  useUpdateStatus,
} from '../../api/hooks';
import { assignableRoles } from '../../features/admin/roles';

const CATEGORY_OPTIONS: Array<{ value: StatusCategory; label: string }> = [
  { value: 'todo', label: 'To do' },
  { value: 'in_progress', label: 'In progress' },
  { value: 'done', label: 'Done' },
];

function categoryBadge(category: StatusCategory) {
  if (category === 'done') return <Badge variant="success">Done</Badge>;
  if (category === 'in_progress') return <Badge variant="info">In progress</Badge>;
  return <Badge variant="neutral">To do</Badge>;
}

/** Empty input means no limit; a non-integer or negative value is invalid. */
function parseWipLimit(value: string): number | null {
  const trimmed = value.trim();
  if (trimmed === '') return null;
  const parsed = Number(trimmed);
  if (!Number.isInteger(parsed) || parsed < 0) return Number.NaN;
  return parsed;
}

interface StatusDialogProps {
  projectId: number;
  status?: StatusRead;
  onClose: () => void;
}

function StatusDialog({ projectId, status, onClose }: StatusDialogProps) {
  const createStatus = useCreateStatus();
  const updateStatus = useUpdateStatus();
  const editing = status !== undefined;
  const [name, setName] = useState(status?.name ?? '');
  const [category, setCategory] = useState<StatusCategory>(status?.category ?? 'todo');
  const [wipLimit, setWipLimit] = useState(
    status?.wip_limit === null || status?.wip_limit === undefined ? '' : String(status.wip_limit),
  );
  const [color, setColor] = useState(status?.color ?? '');
  const [isDefault, setIsDefault] = useState(status?.is_default ?? false);
  const [error, setError] = useState<string | null>(null);

  const pending = createStatus.isPending || updateStatus.isPending;
  const parsedWip = parseWipLimit(wipLimit);
  const wipInvalid = Number.isNaN(parsedWip);
  const canSubmit = name.trim() !== '' && !wipInvalid && !pending;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!canSubmit) return;
    setError(null);
    try {
      if (editing) {
        const payload: {
          name: string;
          category: StatusCategory;
          wip_limit: number | null;
          color: string | null;
          is_default?: boolean;
        } = {
          name: name.trim(),
          category,
          wip_limit: parsedWip,
          color: color.trim() === '' ? null : color.trim(),
        };
        if (isDefault !== status.is_default) payload.is_default = isDefault;
        await updateStatus.mutateAsync({ projectId, statusId: status.id, payload });
        toast.success('Status updated');
      } else {
        await createStatus.mutateAsync({
          projectId,
          payload: {
            name: name.trim(),
            category,
            wip_limit: parsedWip,
            color: color.trim() === '' ? null : color.trim(),
            is_default: isDefault,
          },
        });
        toast.success('Status created');
      }
      onClose();
    } catch (cause) {
      setError(errorMessage(cause, 'Could not save the status.'));
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title={editing ? `Edit ${status.name}` : 'New status'}
      description="Statuses are the board columns, shared by every board in the project."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error !== null ? (
          <Alert variant="error" role="alert">
            {error}
          </Alert>
        ) : null}
        <FormField
          id="status-name"
          label="Name"
          value={name}
          onChange={(value) => {
            setName(value);
            setError(null);
          }}
          required
        />
        <SelectField
          id="status-category"
          label="Category"
          value={category}
          onChange={(value) => setCategory(value as StatusCategory)}
          options={CATEGORY_OPTIONS.map((option) => ({
            value: option.value,
            label: option.label,
          }))}
        />
        <FormField
          id="status-wip-limit"
          label="WIP limit (optional)"
          type="number"
          min={0}
          value={wipLimit}
          onChange={(value) => {
            setWipLimit(value);
            setError(null);
          }}
          hint="Warn when more tasks than this sit in the column. Leave empty for no limit."
          error={wipInvalid ? 'Use a whole number of 0 or more.' : undefined}
        />
        <FormField
          id="status-color"
          label="Color (optional)"
          value={color}
          onChange={setColor}
          hint="A short color name or token, for example blue."
        />
        <div className="flex items-center gap-3">
          <Switch
            id="status-is-default"
            checked={isDefault}
            onCheckedChange={setIsDefault}
            disabled={status?.is_default === true}
            aria-label="Default status"
          />
          <label htmlFor="status-is-default" className="text-sm text-fg">
            Default status for new tasks
          </label>
        </div>
        {status?.is_default === true ? (
          <p className="text-caption text-fg-faint">
            This is already the default. Make another status the default instead.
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
          <Button type="submit" className="touch-target" disabled={!canSubmit} loading={pending}>
            {editing ? 'Save status' : 'Create status'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/**
 * Status administration: ordered list with reorder controls, default/WIP/
 * category editing, create and delete. Server invariants (one default, last
 * status, in-use status) surface as inline errors instead of being guessed.
 */
export function StatusesSection({ project }: { project: ProjectRead }) {
  const statuses = useProjectStatuses(project.id);
  const updateStatus = useUpdateStatus();
  const deleteStatus = useDeleteStatus();
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<StatusRead | null>(null);
  const [deleting, setDeleting] = useState<StatusRead | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const canManage = assignableRoles(project.role).length > 0;
  const items = statuses.data?.items ?? [];

  const move = (index: number, direction: -1 | 1) => {
    const status = items[index];
    if (status === undefined) return;
    const payload =
      direction === -1
        ? {
            after_status_id: index >= 2 ? items[index - 2].id : null,
            before_status_id: items[index - 1].id,
          }
        : {
            after_status_id: items[index + 1].id,
            before_status_id: index + 2 < items.length ? items[index + 2].id : null,
          };
    updateStatus.mutate(
      { projectId: project.id, statusId: status.id, payload },
      {
        onError: (cause) => toast.error(errorMessage(cause, 'Could not reorder the status.')),
      },
    );
  };

  const handleDelete = () => {
    if (deleting === null) return;
    setDeleteError(null);
    deleteStatus.mutate(
      { projectId: project.id, statusId: deleting.id },
      {
        onSuccess: () => {
          toast.success(`${deleting.name} deleted`);
          setDeleting(null);
        },
        onError: (cause) => setDeleteError(errorMessage(cause, 'Could not delete the status.')),
      },
    );
  };

  return (
    <Card className="space-y-4 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="statuses-heading" className="text-lg font-semibold text-fg">
            Statuses
          </h2>
          <p className="text-sm text-fg-muted">
            Board columns in order. One status is the default for new tasks.
          </p>
        </div>
        {canManage ? (
          <Button type="button" className="touch-target" onClick={() => setCreating(true)}>
            New status
          </Button>
        ) : null}
      </div>
      {!canManage ? (
        <Alert variant="info" role="status">
          Only project admins and owners can manage statuses.
        </Alert>
      ) : null}
      {statuses.isLoading ? (
        <p className="text-sm text-fg-muted">Loading statuses…</p>
      ) : statuses.isError ? (
        <Alert variant="error" role="alert">
          {errorMessage(statuses.error, 'Could not load the statuses.')}{' '}
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => void statuses.refetch()}
          >
            Retry
          </Button>
        </Alert>
      ) : items.length === 0 ? (
        <p className="text-sm text-fg-muted">No statuses yet.</p>
      ) : (
        <ol
          className="divide-y divide-border rounded-lg border border-border"
          aria-labelledby="statuses-heading"
        >
          {items.map((status, index) => (
            <li key={status.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
              <span className="w-6 text-right font-mono text-caption text-fg-subtle">
                {index + 1}
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-medium text-fg">{status.name}</span>
                  {categoryBadge(status.category)}
                  {status.is_default ? <Badge variant="info">Default</Badge> : null}
                  {status.wip_limit !== null ? (
                    <Badge variant="warning">WIP {status.wip_limit}</Badge>
                  ) : null}
                  {status.color ? (
                    <span className="text-caption text-fg-muted">{status.color}</span>
                  ) : null}
                </span>
              </span>
              {canManage ? (
                <span className="flex flex-wrap items-center gap-1">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="touch-target"
                    aria-label={`Move ${status.name} up`}
                    disabled={index === 0 || updateStatus.isPending}
                    onClick={() => move(index, -1)}
                  >
                    Up
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="touch-target"
                    aria-label={`Move ${status.name} down`}
                    disabled={index === items.length - 1 || updateStatus.isPending}
                    onClick={() => move(index, 1)}
                  >
                    Down
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    className="touch-target"
                    aria-label={`Edit ${status.name}`}
                    onClick={() => setEditing(status)}
                  >
                    Edit
                  </Button>
                  <Button
                    type="button"
                    variant="danger-outline"
                    size="sm"
                    className="touch-target"
                    aria-label={`Delete ${status.name}`}
                    onClick={() => {
                      setDeleteError(null);
                      setDeleting(status);
                    }}
                  >
                    Delete
                  </Button>
                </span>
              ) : null}
            </li>
          ))}
        </ol>
      )}
      {creating ? <StatusDialog projectId={project.id} onClose={() => setCreating(false)} /> : null}
      {editing ? (
        <StatusDialog
          key={editing.id}
          projectId={project.id}
          status={editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
      {deleting ? (
        <ConfirmDialog
          open
          title={`Delete ${deleting.name}?`}
          description="A status that still owns tasks (even deleted ones) cannot be deleted, and a project must keep at least one status."
          confirmLabel="Delete status"
          variant="danger"
          loading={deleteStatus.isPending}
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

import { Alert, Button, Dialog, FormField, SelectField } from '@ui';
import { type FormEvent, useState } from 'react';
import { errorMessage } from '../../api/errors';
import type { Role } from '../../api/types';
import { roleLabel } from '../../features/admin/roles';

interface AddMemberDialogProps {
  title: string;
  description?: string;
  /**
   * Known user candidates. Without them (or when the list is empty) the
   * dialog falls back to a numeric user id, the only identifier the
   * membership endpoints accept.
   */
  userOptions?: ReadonlyArray<{ value: string; label: string }>;
  roles: readonly Role[];
  /** Resolve on success; a rejection is shown inline and keeps the dialog open. */
  onSubmit: (userId: number, role: Role) => Promise<unknown>;
  onClose: () => void;
}

/** Add a member to a workspace or project with a role the caller may grant. */
export function AddMemberDialog({
  title,
  description,
  userOptions,
  roles,
  onSubmit,
  onClose,
}: AddMemberDialogProps) {
  const candidates = userOptions ?? [];
  const usePicker = candidates.length > 0;
  const [userId, setUserId] = useState('');
  // The candidate list can arrive after mount (workspace member query), so
  // derive the effective id instead of freezing the initial choice: a late
  // picker is preselected rather than showing an empty select.
  const effectiveUserId = userId !== '' ? userId : (candidates[0]?.value ?? '');
  const [role, setRole] = useState<Role>(() =>
    roles.includes('member') ? 'member' : (roles[0] ?? 'viewer'),
  );
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const parsedUserId = Number.parseInt(effectiveUserId, 10);
  const validUserId = Number.isInteger(parsedUserId) && parsedUserId > 0;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!validUserId || pending) return;
    setError(null);
    setPending(true);
    try {
      await onSubmit(parsedUserId, role);
      onClose();
    } catch (cause) {
      setError(errorMessage(cause, 'Could not add the member.'));
    } finally {
      setPending(false);
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title={title}
      description={description}
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {error !== null ? (
          <Alert variant="error" role="alert">
            {error}
          </Alert>
        ) : null}
        {usePicker ? (
          <SelectField
            id="add-member-user"
            label="User"
            value={effectiveUserId}
            onChange={setUserId}
            options={candidates.map((candidate) => ({
              value: candidate.value,
              label: candidate.label,
            }))}
            disabled={pending}
          />
        ) : (
          <FormField
            id="add-member-user"
            label="User ID"
            type="number"
            min={1}
            value={userId}
            onChange={(value) => {
              setUserId(value);
              setError(null);
            }}
            hint="The numeric id of an existing user account."
            required
          />
        )}
        <SelectField
          id="add-member-role"
          label="Role"
          value={role}
          onChange={(value) => setRole(value as Role)}
          options={roles.map((option) => ({ value: option, label: roleLabel(option) }))}
          disabled={pending}
        />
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
          <Button type="submit" className="touch-target" disabled={!validUserId} loading={pending}>
            Add member
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

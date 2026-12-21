import {
  Badge,
  Button,
  type Column,
  ConfirmDialog,
  DataTable,
  Dialog,
  ErrorSummary,
  type ErrorSummaryItem,
  FormField,
  PageLayout,
  Skeleton,
  Switch,
} from '@ui';
import { type FormEvent, useState } from 'react';
import { Navigate } from 'react-router-dom';
import { toast } from 'sonner';
import { toErrorSummaryItems } from '../api/errors';
import {
  type User,
  useAdminRevokeAllUserSessions,
  useAdminRevokeUserSession,
  useAdminUserSessions,
  useAdminUsers,
  useCreateAdminUser,
  useMe,
  usePatchAdminUser,
  useResetAdminUserMfa,
  useResetAdminUserPassword,
  useSendAdminUserInvitation,
} from '../api/hooks';
import { formatDateTime } from '../features/shared/dates';

function DialogActions({
  cancelLabel,
  submitLabel,
  submitDisabled,
  submitting,
  onCancel,
}: {
  cancelLabel: string;
  submitLabel: string;
  submitDisabled?: boolean;
  submitting: boolean;
  onCancel: () => void;
}) {
  return (
    <div className="flex justify-end gap-2 pt-2">
      <Button
        type="button"
        variant="secondary"
        className="touch-target"
        onClick={onCancel}
        disabled={submitting}
      >
        {cancelLabel}
      </Button>
      <Button type="submit" className="touch-target" disabled={submitDisabled} loading={submitting}>
        {submitLabel}
      </Button>
    </div>
  );
}

function CreateUserDialog({ onClose }: { onClose: () => void }) {
  const createUser = useCreateAdminUser();
  const [username, setUsername] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [isAdmin, setIsAdmin] = useState(false);
  const [errors, setErrors] = useState<ErrorSummaryItem[]>([]);

  const incomplete = !username.trim() || !displayName.trim() || !password;

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    setErrors([]);
    const payload = {
      username: username.trim(),
      display_name: displayName.trim(),
      password,
      ...(email.trim() ? { email: email.trim() } : {}),
      is_instance_admin: isAdmin,
    };
    setPassword('');
    createUser.mutate(payload, {
      onSuccess: () => {
        toast.success('User created');
        onClose();
      },
      onError: (error) =>
        setErrors(
          toErrorSummaryItems(error, {
            username: 'create-username',
            display_name: 'create-display-name',
            email: 'create-email',
            password: 'create-password',
          }),
        ),
    });
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title="Add user"
      description="Create a new Dispatch account. There is no public signup."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <ErrorSummary errors={errors} />
        <FormField
          id="create-username"
          label="Username"
          autoComplete="off"
          value={username}
          onChange={setUsername}
          required
        />
        <FormField
          id="create-display-name"
          label="Display name"
          autoComplete="off"
          value={displayName}
          onChange={setDisplayName}
          required
        />
        <FormField
          id="create-email"
          label="Email (optional)"
          type="text"
          autoComplete="off"
          value={email}
          onChange={setEmail}
        />
        <FormField
          id="create-password"
          label="Password"
          type="password"
          autoComplete="new-password"
          value={password}
          onChange={setPassword}
          required
          hint="At least 15 characters. Common passwords are rejected."
        />
        <div className="flex items-center gap-3">
          <Switch
            id="create-is-instance-admin"
            checked={isAdmin}
            onCheckedChange={setIsAdmin}
            aria-label="Instance admin"
          />
          <label htmlFor="create-is-instance-admin" className="text-sm text-fg">
            Instance admin
          </label>
        </div>
        <DialogActions
          cancelLabel="Cancel"
          submitLabel="Create user"
          submitDisabled={incomplete}
          submitting={createUser.isPending}
          onCancel={onClose}
        />
      </form>
    </Dialog>
  );
}

function EditUserDialog({ user, onClose }: { user: User; onClose: () => void }) {
  const patchUser = usePatchAdminUser();
  const [displayName, setDisplayName] = useState(user.display_name);
  const [isAdmin, setIsAdmin] = useState(user.is_instance_admin);
  const [isDisabled, setIsDisabled] = useState(user.is_disabled);
  const [errors, setErrors] = useState<ErrorSummaryItem[]>([]);

  const unchanged =
    displayName.trim() === user.display_name &&
    isAdmin === user.is_instance_admin &&
    isDisabled === user.is_disabled;

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    setErrors([]);
    const payload: { display_name?: string; is_instance_admin?: boolean; is_disabled?: boolean } =
      {};
    if (displayName.trim() !== user.display_name) payload.display_name = displayName.trim();
    if (isAdmin !== user.is_instance_admin) payload.is_instance_admin = isAdmin;
    if (isDisabled !== user.is_disabled) payload.is_disabled = isDisabled;
    patchUser.mutate(
      { id: user.id, payload },
      {
        onSuccess: () => {
          toast.success('User updated');
          onClose();
        },
        onError: (error) =>
          setErrors(toErrorSummaryItems(error, { display_name: 'edit-display-name' })),
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={`Edit ${user.display_name}`}
      description={`@${user.username}`}
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <ErrorSummary errors={errors} />
        <FormField
          id="edit-display-name"
          label="Display name"
          autoComplete="off"
          value={displayName}
          onChange={setDisplayName}
          required
        />
        <div className="flex items-center gap-3">
          <Switch
            id="edit-is-instance-admin"
            checked={isAdmin}
            onCheckedChange={setIsAdmin}
            aria-label="Instance admin"
          />
          <label htmlFor="edit-is-instance-admin" className="text-sm text-fg">
            Instance admin
          </label>
        </div>
        <div className="flex items-center gap-3">
          <Switch
            id="edit-is-disabled"
            checked={isDisabled}
            onCheckedChange={setIsDisabled}
            aria-label="Disabled"
          />
          <label htmlFor="edit-is-disabled" className="text-sm text-fg">
            Disabled
          </label>
        </div>
        <DialogActions
          cancelLabel="Cancel"
          submitLabel="Save changes"
          submitDisabled={unchanged || !displayName.trim()}
          submitting={patchUser.isPending}
          onCancel={onClose}
        />
      </form>
    </Dialog>
  );
}

function ResetPasswordDialog({ user, onClose }: { user: User; onClose: () => void }) {
  const resetPassword = useResetAdminUserPassword();
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [errors, setErrors] = useState<ErrorSummaryItem[]>([]);

  const incomplete = !password || !confirmPassword;

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (password !== confirmPassword) {
      // Every submit attempt clears the secrets, client-validation
      // failures included.
      setPassword('');
      setConfirmPassword('');
      setErrors([{ fieldId: 'reset-confirm-password', message: 'Passwords do not match.' }]);
      return;
    }
    setErrors([]);
    const newPassword = password;
    // The new password is never echoed back: both fields clear as soon as
    // the attempt is made and the dialog unmounts on success.
    setPassword('');
    setConfirmPassword('');
    resetPassword.mutate(
      { id: user.id, password: newPassword },
      {
        onSuccess: () => {
          toast.success(`Password reset for ${user.display_name}`);
          onClose();
        },
        onError: (error) => setErrors(toErrorSummaryItems(error, { password: 'reset-password' })),
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={`Reset password for ${user.display_name}`}
      description={`@${user.username}`}
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <p className="text-sm text-danger-700">
          Resetting this password revokes all of {user.display_name}&rsquo;s existing sessions. They
          will need to sign in with the new password.
        </p>
        <ErrorSummary errors={errors} />
        <FormField
          id="reset-password"
          label="New password"
          type="password"
          autoComplete="new-password"
          value={password}
          onChange={setPassword}
          required
          hint="At least 15 characters. Common passwords are rejected."
        />
        <FormField
          id="reset-confirm-password"
          label="Confirm new password"
          type="password"
          autoComplete="new-password"
          value={confirmPassword}
          onChange={setConfirmPassword}
          required
        />
        <DialogActions
          cancelLabel="Cancel"
          submitLabel="Reset password"
          submitDisabled={incomplete}
          submitting={resetPassword.isPending}
          onCancel={onClose}
        />
      </form>
    </Dialog>
  );
}

/**
 * Instance-admin user management. Instance admins only: the nav entry is
 * hidden for everyone else, this guard redirects non-admins away, and the
 * API enforces the same rule server-side.
 */
function SessionsDialog({ user, onClose }: { user: User; onClose: () => void }) {
  const sessions = useAdminUserSessions(user.id);
  const revoke = useAdminRevokeUserSession(user.id);
  const revokeAll = useAdminRevokeAllUserSessions(user.id);
  const items = sessions.data?.items ?? [];
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={`Sessions for ${user.username}`}
      description="Live browser sessions for this account. Revoking signs that device out."
    >
      <div className="space-y-4">
        {sessions.isLoading ? (
          <Skeleton lines={3} />
        ) : sessions.isError ? (
          <p role="alert" className="text-small text-danger-700">
            Could not load sessions.
          </p>
        ) : items.length === 0 ? (
          <p className="text-small text-fg-muted">No live sessions.</p>
        ) : (
          <ul className="divide-y divide-border">
            {items.map((session) => (
              <li key={session.id} className="flex flex-wrap items-center gap-2 py-2">
                <span className="text-small text-fg-muted">#{session.id}</span>
                {session.is_current ? <Badge variant="info">This device</Badge> : null}
                {session.mfa_verified ? <Badge variant="success">MFA</Badge> : null}
                <span className="text-small text-fg-muted">
                  Last seen {formatDateTime(session.last_seen_at)}
                </span>
                <span className="ms-auto">
                  <Button
                    type="button"
                    size="sm"
                    variant="danger-outline"
                    className="touch-target"
                    aria-label={`Revoke session ${session.id}`}
                    loading={revoke.isPending}
                    onClick={() => revoke.mutate(session.id)}
                  >
                    Revoke
                  </Button>
                </span>
              </li>
            ))}
          </ul>
        )}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Close
          </Button>
          <Button
            type="button"
            variant="danger-outline"
            className="touch-target"
            loading={revokeAll.isPending}
            disabled={items.length === 0}
            onClick={() => revokeAll.mutate()}
          >
            Revoke all sessions
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

export function AdminUsersPage() {
  const me = useMe();
  const isAdmin = me.data?.is_instance_admin === true;
  const users = useAdminUsers(isAdmin);
  const resetMfa = useResetAdminUserMfa();
  const sendInvitation = useSendAdminUserInvitation();

  const [createOpen, setCreateOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<User | null>(null);
  const [resettingUser, setResettingUser] = useState<User | null>(null);
  const [resettingMfaUser, setResettingMfaUser] = useState<User | null>(null);
  const [sessionsUser, setSessionsUser] = useState<User | null>(null);

  if (me.isLoading) {
    return (
      <PageLayout title="Users">
        <Skeleton lines={2} />
      </PageLayout>
    );
  }
  if (!isAdmin) {
    return <Navigate to="/" replace />;
  }

  const userActions = (user: User) => (
    <div className="flex flex-wrap gap-2">
      <Button
        type="button"
        variant="secondary"
        size="sm"
        className="touch-target"
        aria-label={`Edit ${user.username}`}
        onClick={() => setEditingUser(user)}
      >
        Edit
      </Button>
      <Button
        type="button"
        variant="secondary"
        size="sm"
        className="touch-target"
        aria-label={`Reset password for ${user.username}`}
        onClick={() => setResettingUser(user)}
      >
        Reset password
      </Button>
      <Button
        type="button"
        variant="secondary"
        size="sm"
        className="touch-target"
        aria-label={`Sessions for ${user.username}`}
        onClick={() => setSessionsUser(user)}
      >
        Sessions
      </Button>
      {user.has_password ? null : (
        <Button
          type="button"
          variant="secondary"
          size="sm"
          className="touch-target"
          aria-label={`Send invitation to ${user.username}`}
          loading={sendInvitation.isPending}
          onClick={() =>
            sendInvitation.mutate(user.id, {
              onSuccess: () => toast.success('Invitation queued'),
              onError: () => toast.error('Could not send the invitation.'),
            })
          }
        >
          Send invitation
        </Button>
      )}
      <Button
        type="button"
        variant="danger-outline"
        size="sm"
        className="touch-target"
        aria-label={`Reset MFA for ${user.username}`}
        onClick={() => setResettingMfaUser(user)}
      >
        Reset MFA
      </Button>
    </div>
  );

  const columns: Column<User>[] = [
    {
      id: 'display_name',
      header: 'Display name',
      sortable: true,
      cell: (user) => user.display_name,
    },
    { id: 'username', header: 'Username', sortable: true, cell: (user) => user.username },
    {
      id: 'email',
      header: 'Email',
      cell: (user) => user.email ?? '—',
    },
    {
      id: 'role',
      header: 'Role',
      cell: (user) =>
        user.is_instance_admin ? (
          <Badge variant="info">Instance admin</Badge>
        ) : (
          <Badge variant="neutral">Member</Badge>
        ),
    },
    {
      id: 'status',
      header: 'Status',
      cell: (user) =>
        user.is_disabled ? (
          <Badge variant="danger">Disabled</Badge>
        ) : (
          <Badge variant="success">Active</Badge>
        ),
    },
    {
      id: 'actions',
      header: 'Actions',
      cell: (user) => userActions(user),
    },
  ];

  return (
    <PageLayout
      title="Users"
      actions={
        <Button type="button" className="touch-target" onClick={() => setCreateOpen(true)}>
          Add user
        </Button>
      }
    >
      <DataTable
        columns={columns}
        data={users.data?.items ?? []}
        keyExtractor={(user) => user.id}
        loading={users.isLoading}
        error={users.isError ? users.error : undefined}
        onRetry={() => void users.refetch()}
        caption="Instance users"
        emptyMessage="No users yet"
        renderCard={(user) => (
          <div className="space-y-2 px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-fg">{user.display_name}</span>
              <span className="text-fg-muted">{user.username}</span>
              {user.is_instance_admin ? (
                <Badge variant="info">Instance admin</Badge>
              ) : (
                <Badge variant="neutral">Member</Badge>
              )}
              {user.is_disabled ? (
                <Badge variant="danger">Disabled</Badge>
              ) : (
                <Badge variant="success">Active</Badge>
              )}
            </div>
            <p className="text-small text-fg-muted">{user.email ?? '—'}</p>
            {userActions(user)}
          </div>
        )}
      />
      {createOpen ? <CreateUserDialog onClose={() => setCreateOpen(false)} /> : null}
      {editingUser ? (
        <EditUserDialog user={editingUser} onClose={() => setEditingUser(null)} />
      ) : null}
      {resettingUser ? (
        <ResetPasswordDialog user={resettingUser} onClose={() => setResettingUser(null)} />
      ) : null}
      {sessionsUser ? (
        <SessionsDialog user={sessionsUser} onClose={() => setSessionsUser(null)} />
      ) : null}
      <ConfirmDialog
        open={resettingMfaUser !== null}
        title={resettingMfaUser ? `Reset MFA for ${resettingMfaUser.username}?` : 'Reset MFA'}
        description="The user's authenticator and recovery codes stop working and every session is signed out. They can enroll again after signing in."
        confirmLabel="Reset MFA"
        loading={resetMfa.isPending}
        onConfirm={() => {
          if (resettingMfaUser === null) return;
          resetMfa.mutate(resettingMfaUser.id, {
            onSuccess: () => {
              toast.success('MFA reset');
              setResettingMfaUser(null);
            },
            onError: () => toast.error('Could not reset MFA.'),
          });
        }}
        onCancel={() => setResettingMfaUser(null)}
        onOpenChange={(next) => {
          if (!next) setResettingMfaUser(null);
        }}
      />
    </PageLayout>
  );
}

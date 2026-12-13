import {
  Button,
  CompletionPanel,
  ErrorSummary,
  type ErrorSummaryItem,
  FirstRunShell,
  FormField,
  Skeleton,
} from '@ui';
import { type FormEvent, useEffect, useRef, useState } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { toErrorSummaryItems } from '../api/errors';
import { type User, useBootstrap, useSetupStatus } from '../api/hooks';

const TOKEN_FIELD_ID = 'setup-token';
const USERNAME_FIELD_ID = 'setup-username';
const DISPLAY_NAME_FIELD_ID = 'setup-display-name';
const PASSWORD_FIELD_ID = 'setup-password';
const CONFIRM_FIELD_ID = 'setup-confirm-password';

const FIELD_IDS: Record<string, string> = {
  setup_token: TOKEN_FIELD_ID,
  username: USERNAME_FIELD_ID,
  display_name: DISPLAY_NAME_FIELD_ID,
  password: PASSWORD_FIELD_ID,
};

/**
 * First-run setup: a single form inside FirstRunShell (no wizard ceremony
 * for one-form setups). The setup token and passwords live only in this
 * component's state — never in the URL or web storage — and the token
 * field is cleared after every submit attempt.
 */
export function SetupPage() {
  const navigate = useNavigate();
  const status = useSetupStatus();
  const bootstrap = useBootstrap();

  const [setupToken, setSetupToken] = useState('');
  const [username, setUsername] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [errors, setErrors] = useState<ErrorSummaryItem[]>([]);
  const [createdUser, setCreatedUser] = useState<User | null>(null);
  const completionHeadingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (createdUser) completionHeadingRef.current?.focus();
  }, [createdUser]);

  // ErrorSummary is mounted from the first render with empty errors so its
  // empty-to-non-empty transition can focus it when a submit fails.
  const errorRegion = <ErrorSummary errors={errors} documentTitle="Set up Dispatch" />;

  if (createdUser) {
    return (
      <FirstRunShell appName="Dispatch" title="Set up Dispatch" errorRegion={errorRegion}>
        <CompletionPanel
          ref={completionHeadingRef}
          title="Setup complete"
          description="The first instance admin account is ready. You are signed in."
          summaryItems={[
            { label: 'Username', value: createdUser.username },
            { label: 'Display name', value: createdUser.display_name },
            { label: 'Password', value: 'hidden', masked: true },
          ]}
          ctaLabel="Open Dispatch"
          onCta={() => navigate('/')}
        />
      </FirstRunShell>
    );
  }

  if (status.data?.setup_completed) {
    return <Navigate to="/login" replace />;
  }

  const incomplete =
    !setupToken.trim() || !username.trim() || !displayName.trim() || !password || !confirmPassword;

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (password !== confirmPassword) {
      // Every submit attempt clears the secrets, client-validation
      // failures included; only the non-secret fields stay filled.
      setSetupToken('');
      setPassword('');
      setConfirmPassword('');
      setErrors([{ fieldId: CONFIRM_FIELD_ID, message: 'Passwords do not match.' }]);
      return;
    }
    setErrors([]);
    const payload = {
      setup_token: setupToken,
      username: username.trim(),
      display_name: displayName.trim(),
      password,
    };
    // Secrets leave component state as soon as the attempt is made; the
    // payload copy is handed to the mutation and never rendered or stored.
    setSetupToken('');
    setPassword('');
    setConfirmPassword('');
    bootstrap.mutate(payload, {
      onSuccess: (user) => setCreatedUser(user),
      onError: (error) =>
        setErrors(toErrorSummaryItems(error, FIELD_IDS, { invalid_setup_token: TOKEN_FIELD_ID })),
    });
  };

  return (
    <FirstRunShell appName="Dispatch" title="Set up Dispatch" errorRegion={errorRegion}>
      {status.isLoading ? (
        <Skeleton lines={2} />
      ) : status.isError ? (
        <div className="space-y-4">
          <p className="text-body text-fg-muted">
            Could not check whether setup has already been completed.
          </p>
          <Button type="button" variant="secondary" onClick={() => void status.refetch()}>
            Try again
          </Button>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <p className="text-body text-fg-muted">
            Enter the one-time setup token from the server startup log to create the first instance
            admin account.
          </p>
          <FormField
            id={TOKEN_FIELD_ID}
            label="Setup token"
            type="password"
            autoComplete="off"
            value={setupToken}
            onChange={setSetupToken}
            required
            hint="Printed once in the server log at startup. It is never saved by this page."
          />
          <FormField
            id={USERNAME_FIELD_ID}
            label="Username"
            autoComplete="username"
            value={username}
            onChange={setUsername}
            required
          />
          <FormField
            id={DISPLAY_NAME_FIELD_ID}
            label="Display name"
            autoComplete="name"
            value={displayName}
            onChange={setDisplayName}
            required
          />
          <FormField
            id={PASSWORD_FIELD_ID}
            label="Password"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={setPassword}
            required
            hint="At least 15 characters. Common passwords are rejected."
          />
          <FormField
            id={CONFIRM_FIELD_ID}
            label="Confirm password"
            type="password"
            autoComplete="new-password"
            value={confirmPassword}
            onChange={setConfirmPassword}
            required
          />
          <Button
            type="submit"
            className="w-full"
            disabled={incomplete}
            loading={bootstrap.isPending}
          >
            Create admin account
          </Button>
          <p className="text-sm text-fg-muted">
            Already set up?{' '}
            <Link to="/login" className="underline underline-offset-2 focus-ring">
              Log in
            </Link>
          </p>
        </form>
      )}
    </FirstRunShell>
  );
}

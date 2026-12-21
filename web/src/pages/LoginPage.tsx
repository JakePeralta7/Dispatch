import { Button, ErrorSummary, type ErrorSummaryItem, FirstRunShell, FormField } from '@ui';
import { type FormEvent, useState } from 'react';
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { toErrorSummaryItems } from '../api/errors';
import {
  useLogin,
  useLogout,
  useMe,
  useMfaChallenge,
  useMfaStatus,
  useOidcConfig,
  useSetupStatus,
} from '../api/hooks';
import { validateNextPath } from '../lib/nextPath';

const USERNAME_FIELD_ID = 'login-username';
const PASSWORD_FIELD_ID = 'login-password';

/**
 * Sign-in page. Redirects to /setup while first-run setup is incomplete and
 * to the validated `next` target when already signed in or after a
 * successful login. Credential failures surface the server's generic
 * message (no account enumeration).
 */
export function LoginPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const next = validateNextPath(searchParams.get('next'));
  const status = useSetupStatus();
  const me = useMe();
  const login = useLogin();
  const logout = useLogout();
  const challenge = useMfaChallenge();
  const mfaStatus = useMfaStatus();
  const oidcConfig = useOidcConfig();

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [challengePending, setChallengePending] = useState(false);
  const [errors, setErrors] = useState<ErrorSummaryItem[]>([]);
  // A reload during the second step recovers the pending state from the
  // server (the half-authenticated session may still read /auth/mfa).
  const mfaPending = challengePending || mfaStatus.data?.pending_challenge === true;

  if (status.data && !status.data.setup_completed) {
    return <Navigate to="/setup" replace />;
  }
  if (me.data) {
    return <Navigate to={next} replace />;
  }

  const incomplete = !username.trim() || !password;
  // SSO button only when the operator enabled it (public probe); the
  // validated next target rides along so the callback can return here.
  const ssoHref = `/api/v1/auth/oidc/login?next=${encodeURIComponent(next)}`;

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    setErrors([]);
    const payload = { username: username.trim(), password };
    setPassword('');
    login.mutate(payload, {
      onSuccess: (result) => {
        if (result.mfa_required) {
          setChallengePending(true);
          return;
        }
        if (result.mfa_setup_required) {
          navigate('/settings/security?setup=1', { replace: true });
          return;
        }
        navigate(next, { replace: true });
      },
      onError: (error) => setErrors(toErrorSummaryItems(error)),
    });
  };

  const handleCancelChallenge = () => {
    logout.mutate(undefined, {
      onSuccess: () => {
        setChallengePending(false);
        setCode('');
        setErrors([]);
      },
    });
  };

  const handleChallenge = (event: FormEvent) => {
    event.preventDefault();
    setErrors([]);
    challenge.mutate(
      { code: code.trim() },
      {
        onSuccess: () => navigate(next, { replace: true }),
        onError: (error) => setErrors(toErrorSummaryItems(error)),
      },
    );
  };

  return (
    <FirstRunShell
      appName="Dispatch"
      title="Log in"
      errorRegion={<ErrorSummary errors={errors} documentTitle="Log in" />}
    >
      {mfaPending ? (
        <form onSubmit={handleChallenge} className="space-y-4" noValidate>
          <p className="text-small text-fg-muted">
            Enter the 6-digit code from your authenticator app, or one of your recovery codes.
          </p>
          <FormField
            id="login-mfa-code"
            label="Authentication code"
            autoComplete="one-time-code"
            value={code}
            onChange={setCode}
            required
          />
          <div className="flex flex-wrap gap-2">
            <Button
              type="submit"
              className="touch-target flex-1"
              disabled={code.trim() === ''}
              loading={challenge.isPending}
            >
              Verify
            </Button>
            <Button
              type="button"
              variant="secondary"
              className="touch-target"
              loading={logout.isPending}
              onClick={handleCancelChallenge}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <FormField
            id={USERNAME_FIELD_ID}
            label="Username"
            autoComplete="username"
            value={username}
            onChange={setUsername}
            required
          />
          <FormField
            id={PASSWORD_FIELD_ID}
            label="Password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={setPassword}
            required
          />
          <Button
            type="submit"
            className="touch-target w-full"
            disabled={incomplete}
            loading={login.isPending}
          >
            Log in
          </Button>
        </form>
      )}
      {mfaPending ? null : (
        <p className="mt-2 text-center text-small text-fg-muted">
          <Link className="underline" to="/forgot-password">
            Forgot password?
          </Link>
        </p>
      )}
      {!mfaPending && oidcConfig.data?.enabled ? (
        <div className="mt-4 space-y-2">
          <p className="text-center text-small text-fg-muted">or</p>
          <Button asChild variant="secondary" className="touch-target w-full">
            <a href={ssoHref}>Continue with single sign-on</a>
          </Button>
        </div>
      ) : null}
    </FirstRunShell>
  );
}

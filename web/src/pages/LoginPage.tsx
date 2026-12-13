import { Button, ErrorSummary, type ErrorSummaryItem, FirstRunShell, FormField } from '@ui';
import { type FormEvent, useState } from 'react';
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { toErrorSummaryItems } from '../api/errors';
import { useLogin, useMe, useSetupStatus } from '../api/hooks';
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

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [errors, setErrors] = useState<ErrorSummaryItem[]>([]);

  if (status.data && !status.data.setup_completed) {
    return <Navigate to="/setup" replace />;
  }
  if (me.data) {
    return <Navigate to={next} replace />;
  }

  const incomplete = !username.trim() || !password;

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    setErrors([]);
    const payload = { username: username.trim(), password };
    setPassword('');
    login.mutate(payload, {
      onSuccess: () => navigate(next, { replace: true }),
      onError: (error) => setErrors(toErrorSummaryItems(error)),
    });
  };

  return (
    <FirstRunShell
      appName="Dispatch"
      title="Log in"
      errorRegion={<ErrorSummary errors={errors} documentTitle="Log in" />}
    >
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
        <Button type="submit" className="w-full" disabled={incomplete} loading={login.isPending}>
          Log in
        </Button>
      </form>
    </FirstRunShell>
  );
}

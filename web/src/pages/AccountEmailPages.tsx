import { Alert, Button, FirstRunShell, FormField } from '@ui';
import { type FormEvent, useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { errorMessage } from '../api/errors';
import {
  useAcceptInvitation,
  useConfirmPasswordReset,
  useRequestPasswordReset,
  useUnsubscribe,
} from '../api/hooks';

/**
 * Read a bearer token from the URL fragment (preferred: fragments are never
 * sent to the server or leaked through Referer) with a query fallback for
 * links generated before the switch.
 */
function tokenFromUrl(searchParams: URLSearchParams, hash: string): string {
  const fromHash = new URLSearchParams(hash.replace(/^#/, '')).get('token');
  return fromHash ?? searchParams.get('token') ?? '';
}

/** Footer-token unsubscribe page (no sign-in required). */
export function UnsubscribePage() {
  const [searchParams] = useSearchParams();
  const location = useLocation();
  const token = tokenFromUrl(searchParams, location.hash);
  const unsubscribe = useUnsubscribe();

  return (
    <FirstRunShell appName="Dispatch" title="Unsubscribe">
      <div className="space-y-4">
        {token === '' ? (
          <Alert variant="warning" role="alert">
            This link is missing its token. Use the unsubscribe link from an email footer.
          </Alert>
        ) : (
          <Button
            type="button"
            className="touch-target w-full"
            loading={unsubscribe.isPending}
            onClick={() => unsubscribe.mutate(token)}
          >
            Unsubscribe from notification email
          </Button>
        )}
        {unsubscribe.data ? (
          <Alert variant={unsubscribe.data.unsubscribed ? 'info' : 'warning'} role="status">
            {unsubscribe.data.unsubscribed
              ? 'You will no longer receive Dispatch notification email. You can re-enable it any time under Notifications in the app.'
              : 'This unsubscribe link is unknown or expired. You can still turn email off under Notifications in the app.'}
          </Alert>
        ) : null}
        {unsubscribe.isError ? (
          <Alert variant="danger" role="alert">
            {errorMessage(unsubscribe.error, 'Could not unsubscribe right now.')}
          </Alert>
        ) : null}
        <p className="text-center text-small text-fg-muted">
          <Link className="underline" to="/login">
            Back to sign in
          </Link>
        </p>
      </div>
    </FirstRunShell>
  );
}

/** Request a password-reset email (the answer never reveals whether the account exists). */
export function ForgotPasswordPage() {
  const [identity, setIdentity] = useState('');
  const request = useRequestPasswordReset();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (identity.trim() === '') return;
    request.mutate(identity.trim());
  };
  return (
    <FirstRunShell appName="Dispatch" title="Reset your password">
      <div className="space-y-4">
        {request.isSuccess ? (
          <Alert variant="info" role="status">
            If that account exists and has an email address, a reset link is on its way.
          </Alert>
        ) : (
          <form onSubmit={submit} className="space-y-4" noValidate>
            <FormField
              id="forgot-identity"
              label="Username or email"
              autoComplete="username"
              value={identity}
              onChange={setIdentity}
              required
            />
            <Button
              type="submit"
              className="touch-target w-full"
              disabled={identity.trim() === ''}
              loading={request.isPending}
            >
              Send reset link
            </Button>
          </form>
        )}
        {request.isError ? (
          <Alert variant="danger" role="alert">
            {errorMessage(request.error, 'Could not request a reset link.')}
          </Alert>
        ) : null}
        <p className="text-center text-small text-fg-muted">
          <Link className="underline" to="/login">
            Back to sign in
          </Link>
        </p>
      </div>
    </FirstRunShell>
  );
}

/** Redeem a reset link and choose a new password. */
export function ResetPasswordPage() {
  const [searchParams] = useSearchParams();
  const location = useLocation();
  const token = tokenFromUrl(searchParams, location.hash);
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [mismatch, setMismatch] = useState(false);
  const confirm = useConfirmPasswordReset();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (password !== confirmation) {
      setMismatch(true);
      return;
    }
    setMismatch(false);
    confirm.mutate({ token, newPassword: password });
  };
  return (
    <FirstRunShell appName="Dispatch" title="Choose a new password">
      <div className="space-y-4">
        {token === '' ? (
          <Alert variant="warning" role="alert">
            This link is missing its token. Request a new reset email.
          </Alert>
        ) : confirm.isSuccess ? (
          <Alert variant="info" role="status">
            Password updated.{' '}
            <Link className="underline" to="/login">
              Sign in
            </Link>{' '}
            with the new password.
          </Alert>
        ) : (
          <form onSubmit={submit} className="space-y-4" noValidate>
            <FormField
              id="reset-password"
              label="New password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={setPassword}
              required
            />
            <FormField
              id="reset-password-confirm"
              label="Confirm new password"
              type="password"
              autoComplete="new-password"
              value={confirmation}
              onChange={setConfirmation}
              required
            />
            {mismatch ? (
              <p role="alert" className="text-small text-danger-700">
                The passwords do not match.
              </p>
            ) : null}
            <Button
              type="submit"
              className="touch-target w-full"
              disabled={password === ''}
              loading={confirm.isPending}
            >
              Set new password
            </Button>
          </form>
        )}
        {confirm.isError ? (
          <Alert variant="danger" role="alert">
            {errorMessage(confirm.error, 'This reset link is invalid or has expired.')}
          </Alert>
        ) : null}
      </div>
    </FirstRunShell>
  );
}

/** Accept an admin invitation by setting the account's first password. */
export function AcceptInvitationPage() {
  const [searchParams] = useSearchParams();
  const location = useLocation();
  const token = tokenFromUrl(searchParams, location.hash);
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [mismatch, setMismatch] = useState(false);
  const accept = useAcceptInvitation();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (password !== confirmation) {
      setMismatch(true);
      return;
    }
    setMismatch(false);
    accept.mutate({ token, password });
  };
  return (
    <FirstRunShell appName="Dispatch" title="Accept your invitation">
      <div className="space-y-4">
        {token === '' ? (
          <Alert variant="warning" role="alert">
            This link is missing its token. Ask an administrator to resend the invitation.
          </Alert>
        ) : accept.isSuccess ? (
          <Alert variant="info" role="status">
            Your password is set.{' '}
            <Link className="underline" to="/login">
              Sign in
            </Link>{' '}
            to continue.
          </Alert>
        ) : (
          <form onSubmit={submit} className="space-y-4" noValidate>
            <FormField
              id="invitation-password"
              label="Choose a password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={setPassword}
              required
            />
            <FormField
              id="invitation-password-confirm"
              label="Confirm password"
              type="password"
              autoComplete="new-password"
              value={confirmation}
              onChange={setConfirmation}
              required
            />
            {mismatch ? (
              <p role="alert" className="text-small text-danger-700">
                The passwords do not match.
              </p>
            ) : null}
            <Button
              type="submit"
              className="touch-target w-full"
              disabled={password === ''}
              loading={accept.isPending}
            >
              Set password and continue
            </Button>
          </form>
        )}
        {accept.isError ? (
          <Alert variant="danger" role="alert">
            {errorMessage(accept.error, 'This invitation is invalid or has expired.')}
          </Alert>
        ) : null}
      </div>
    </FirstRunShell>
  );
}

import { Button, Skeleton } from '@ui';
import type { ReactNode } from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { ApiError } from '../api/client';
import { errorMessage } from '../api/errors';
import { useMe, useSetupStatus } from '../api/hooks';

function LoadingSkeleton() {
  return (
    <div className="p-6 lg:p-8" aria-busy="true">
      <Skeleton lines={2} />
    </div>
  );
}

function QueryError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="space-y-4 p-6 lg:p-8">
      <p className="text-body text-danger-700">{message}</p>
      <Button type="button" variant="secondary" onClick={onRetry}>
        Try again
      </Button>
    </div>
  );
}

/**
 * Fail-closed setup gate for the authenticated area: while setup is
 * incomplete every route redirects to /setup (unless already there).
 */
export function RequireSetup(): ReactNode {
  const status = useSetupStatus();
  const location = useLocation();

  if (status.isLoading) return <LoadingSkeleton />;
  if (status.isError) {
    return (
      <QueryError
        message={errorMessage(status.error, 'Could not check setup status.')}
        onRetry={() => void status.refetch()}
      />
    );
  }
  if (status.data && !status.data.setup_completed && location.pathname !== '/setup') {
    return <Navigate to="/setup" replace />;
  }
  return <Outlet />;
}

/**
 * Authentication gate: a 401 from useMe redirects to /login carrying the
 * validated-intent path in `next` (validation happens on the login page).
 * Other failures show a retry instead of bouncing the user around.
 */
export function RequireAuth(): ReactNode {
  const me = useMe();
  const location = useLocation();

  if (me.isLoading) return <LoadingSkeleton />;
  if (me.isError) {
    if (me.error instanceof ApiError && me.error.status === 401) {
      const next = encodeURIComponent(`${location.pathname}${location.search}`);
      return <Navigate to={`/login?next=${next}`} replace />;
    }
    // Offline gets a specific message: the shell still renders from the
    // service worker, but the session check (deliberately not cached) needs
    // the network, while recently viewed data stays readable once in.
    const offline = typeof navigator !== 'undefined' && navigator.onLine === false;
    return (
      <QueryError
        message={
          offline
            ? "You're offline, so your session can't be checked. Reconnect and retry."
            : errorMessage(me.error, 'Could not verify your session.')
        }
        onRetry={() => void me.refetch()}
      />
    );
  }
  return <Outlet />;
}

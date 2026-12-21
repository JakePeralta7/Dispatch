import { Button, Skeleton } from '@ui';
import { type ReactNode, useEffect } from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { ApiError } from '../api/client';
import { errorMessage } from '../api/errors';
import { useMe, useSetupStatus } from '../api/hooks';
import { readOfflineProfile, saveOfflineProfile } from '../lib/offline/offlineProfile';

function isOffline(): boolean {
  return typeof navigator !== 'undefined' && navigator.onLine === false;
}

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
    // Offline reopen: setup is a one-time server fact and a stored offline
    // profile proves it completed. Online, the server check stays
    // authoritative and this fallback never applies.
    if (isOffline() && readOfflineProfile() !== null) return <Outlet />;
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
 * Authentication gate.
 *
 * - A 401 always redirects to /login (with a validated `next` target), even
 *   when an offline profile exists.
 * - Offline with a stored, non-secret identity renders the shell for
 *   read-only use; the decision is made BEFORE the loading check and does
 *   not depend on the retrying session query, so mounting the shell (which
 *   observes /auth/me too) cannot flip the guard back to a skeleton and
 *   unmount it in a loop.
 * - Online, /auth/me is authoritative; a reconnect refetches it.
 */
export function RequireAuth(): ReactNode {
  const me = useMe();
  const location = useLocation();
  const offline = isOffline();
  const offlineProfile = offline ? readOfflineProfile() : null;
  const usingOfflineProfile = offlineProfile !== null;

  // Keep the offline identity fresh whenever the online check succeeds.
  useEffect(() => {
    if (me.data !== undefined) saveOfflineProfile(me.data);
  }, [me.data]);

  // Revalidate as soon as connectivity returns: a 401 then redirects to
  // /login instead of leaving the offline shell up.
  useEffect(() => {
    if (!usingOfflineProfile) return;
    const onOnline = () => void me.refetch();
    window.addEventListener('online', onOnline);
    return () => window.removeEventListener('online', onOnline);
  }, [usingOfflineProfile, me.refetch]);

  if (me.error instanceof ApiError && me.error.status === 401) {
    const next = encodeURIComponent(`${location.pathname}${location.search}`);
    return <Navigate to={`/login?next=${next}`} replace />;
  }
  if (usingOfflineProfile) return <Outlet />;
  if (me.isLoading) return <LoadingSkeleton />;
  if (me.isError) {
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

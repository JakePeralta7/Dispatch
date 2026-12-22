import { Button, Dialog } from '@ui';
import { type ReactNode, useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  pendingLeaveAction,
  requestLeave,
  resolveLeaveRequest,
  retainUnsavedSettingsDraft,
  subscribeLeaveRequests,
} from './leaveGuardState';

export interface LeaveGuardOptions {
  /** Whether the page currently holds unsaved edits (including secret drafts). */
  dirty: boolean;
  /**
   * Optional save action offered by the leave dialog. Resolve true when the
   * save succeeded; the requested navigation then proceeds.
   */
  onSave?: () => Promise<boolean>;
  saveLabel?: string;
  /** Extra dialog copy describing what would be lost. */
  description?: ReactNode;
}

export interface LeaveGuard {
  /** A leave request is waiting for the user's decision. */
  blocked: boolean;
  /** The confirm dialog element, or null while nothing is pending. */
  dialog: ReactNode;
}

/**
 * In-app leave guard for settings drafts, for react-router's non-data
 * `BrowserRouter` (this app): intercepts internal anchor clicks (sidebar,
 * breadcrumbs, palette links), back/forward popstate and programmatic
 * requests (`requestLeave`, used by the palette and Sign out), then shows a
 * Keep editing / Save and leave / Discard and leave dialog. Hash-only
 * navigation (section jump, deep links) is never blocked, and the browser's
 * beforeunload confirmation still covers tab close/reload.
 */
export function useLeaveGuard({
  dirty,
  onSave,
  saveLabel = 'Save and leave',
  description,
}: LeaveGuardOptions): LeaveGuard {
  const navigate = useNavigate();
  const location = useLocation();
  const [pending, setPending] = useState<(() => void) | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => subscribeLeaveRequests(() => setPending(() => pendingLeaveAction())), []);

  useEffect(() => {
    if (!dirty) return;
    const release = retainUnsavedSettingsDraft();
    const guard = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', guard);
    return () => {
      release();
      window.removeEventListener('beforeunload', guard);
    };
  }, [dirty]);

  useEffect(() => {
    if (!dirty) return;
    const onClick = (event: MouseEvent) => {
      if (
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey
      ) {
        return;
      }
      const anchor = (event.target as Element | null)?.closest?.('a[href]');
      if (!(anchor instanceof HTMLAnchorElement)) return;
      if (anchor.target !== '' && anchor.target !== '_self') return;
      if (anchor.hasAttribute('download')) return;
      const raw = anchor.getAttribute('href') ?? '';
      if (raw === '' || raw.startsWith('#')) return;
      const url = new URL(anchor.href, window.location.href);
      if (url.origin !== window.location.origin) return;
      // Same page + query means a hash/deep-link change only: never a leave.
      // Compare against the router location, not window.location (they match
      // in the app; memory routers in tests keep window.location at '/').
      if (url.pathname === location.pathname && url.search === location.search) {
        return;
      }
      event.preventDefault();
      requestLeave(() => navigate(`${url.pathname}${url.search}${url.hash}`));
    };
    document.addEventListener('click', onClick, true);
    return () => document.removeEventListener('click', onClick, true);
  }, [dirty, location.pathname, location.search, navigate]);

  // Back/forward: while dirty, keep one sentinel history entry on top so the
  // first Back lands on the same URL; re-arm it and ask. Discard removes both
  // entries (the sentinel and the duplicate) in one go.
  useEffect(() => {
    if (!dirty) return;
    // MemoryRouter-style tests keep the router state outside window.history;
    // arming the sentinel there would only pollute the jsdom history.
    if (location.pathname !== window.location.pathname) return;
    const href = window.location.href;
    window.history.pushState({ leaveGuard: true }, '', href);
    let discarding = false;
    const onPopState = () => {
      if (discarding) return;
      window.history.pushState({ leaveGuard: true }, '', href);
      requestLeave(() => {
        discarding = true;
        window.history.go(-2);
      });
    };
    window.addEventListener('popstate', onPopState);
    return () => {
      window.removeEventListener('popstate', onPopState);
      // Dirty resolved without leaving (save/discard): drop the sentinel.
      if (!discarding && window.history.state?.leaveGuard === true) {
        window.history.back();
      }
    };
  }, [dirty, location.pathname]);

  const saveAndLeave = async () => {
    if (onSave === undefined || saving) return;
    setSaving(true);
    try {
      resolveLeaveRequest(await onSave());
    } finally {
      setSaving(false);
    }
  };

  const dialog =
    pending === null ? null : (
      <Dialog
        open
        onOpenChange={(open) => {
          if (!open && !saving) resolveLeaveRequest(false);
        }}
        title="Unsaved settings changes"
        description="Leaving this page discards edits that have not been saved."
        footer={
          <>
            <Button
              variant="secondary"
              onClick={() => resolveLeaveRequest(false)}
              disabled={saving}
            >
              Keep editing
            </Button>
            {onSave !== undefined ? (
              <Button onClick={() => void saveAndLeave()} loading={saving}>
                {saveLabel}
              </Button>
            ) : null}
            <Button variant="danger" onClick={() => resolveLeaveRequest(true)} disabled={saving}>
              Discard and leave
            </Button>
          </>
        }
      >
        <p className="text-sm text-fg-muted">
          {description ??
            'Your unsaved fields and any pending secret replacement or clear will be lost.'}
        </p>
      </Dialog>
    );

  return { blocked: pending !== null, dialog };
}

/**
 * Cross-component coordination for the settings leave guards.
 *
 * The guard itself (blocker dialog, beforeunload, link/popstate intercept) is
 * page-local in `useLeaveGuard`. This module is the shared channel for the two
 * things a page cannot see:
 *
 * - the shell's Sign out button asks whether any mounted settings draft is
 *   dirty before it destroys the session;
 * - programmatic navigations (the command palette) can request a leave so the
 *   active guard gets to confirm it first.
 */
let dirtySources = 0;
let pendingLeave: (() => void) | null = null;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

/** Keep the dirty count raised while the returned cleanup has not run. */
export function retainUnsavedSettingsDraft(): () => void {
  dirtySources += 1;
  return () => {
    dirtySources = Math.max(0, dirtySources - 1);
  };
}

export function hasUnsavedSettingsDraft(): boolean {
  return dirtySources > 0;
}

/**
 * Run `action` now when nothing is dirty, otherwise hand it to the active
 * guard's dialog: the user confirms (running it) or stays (dropping it).
 */
export function requestLeave(action: () => void): void {
  if (!hasUnsavedSettingsDraft()) {
    action();
    return;
  }
  pendingLeave = action;
  emit();
}

export function subscribeLeaveRequests(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function pendingLeaveAction(): (() => void) | null {
  return pendingLeave;
}

export function resolveLeaveRequest(leave: boolean): void {
  const action = pendingLeave;
  pendingLeave = null;
  emit();
  if (leave && action !== null) action();
}

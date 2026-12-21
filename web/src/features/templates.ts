/** Shared template UI helpers: idempotency keys and human labels. */

import type { AssigneePolicy } from '../api/types';

/** A per-submission retry key; crypto.randomUUID when the runtime has it. */
export function newIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `tpl-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

/** Human labels for the project-template assignee policy. */
export const ASSIGNEE_POLICY_LABELS: Record<AssigneePolicy, string> = {
  drop: 'Leave unassigned',
  owner: 'Assign the new project owner',
  caller: 'Assign me',
  preserve: 'Keep original assignee when they have access',
};

export const ASSIGNEE_POLICY_OPTIONS: { value: AssigneePolicy; label: string }[] = (
  Object.entries(ASSIGNEE_POLICY_LABELS) as [AssigneePolicy, string][]
).map(([value, label]) => ({ value, label }));

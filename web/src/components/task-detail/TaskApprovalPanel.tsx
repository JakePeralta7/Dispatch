/**
 * Task approval panel (EAB-103): current request, approver votes, decision
 * actions and the activity-backed history. The task detail payload embeds the
 * whole approval, so every action refetches the detail through the hooks'
 * invalidation instead of maintaining a second cache.
 */

import { Badge, Button, CheckboxField, FormField, SelectField } from '@ui';
import { useState } from 'react';
import { toast } from 'sonner';
import {
  type ApprovalDecisionPayload,
  type ProjectMemberRead,
  type TaskApprovalRead,
  type TaskDetailRead,
  useCancelTaskApproval,
  useDecideTaskApproval,
  useRequestTaskApproval,
} from '../../api/hooks';

type ApprovalState = TaskApprovalRead['state'];

const STATE_LABELS: Record<ApprovalState, string> = {
  not_required: 'Not requested',
  pending: 'Pending',
  approved: 'Approved',
  changes_requested: 'Changes requested',
  rejected: 'Rejected',
  cancelled: 'Cancelled',
};

const STATE_VARIANTS: Record<ApprovalState, 'neutral' | 'warning' | 'info' | 'danger' | 'success'> =
  {
    not_required: 'neutral',
    pending: 'warning',
    approved: 'success',
    changes_requested: 'warning',
    rejected: 'danger',
    cancelled: 'neutral',
  };

const DECISION_LABELS: Record<string, string> = {
  pending: 'Pending',
  approved: 'Approved',
  changes_requested: 'Changes requested',
  rejected: 'Rejected',
};

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'The approval action failed.';
}

export function TaskApprovalPanel({
  projectId,
  detail,
  members,
  readOnly,
}: {
  projectId: number;
  detail: TaskDetailRead;
  members: readonly ProjectMemberRead[];
  readOnly: boolean;
}) {
  const approval = detail.approval;
  const requestApproval = useRequestTaskApproval(projectId);
  const decideApproval = useDecideTaskApproval(projectId);
  const cancelApproval = useCancelTaskApproval(projectId);
  const [formOpen, setFormOpen] = useState(false);
  const [approverIds, setApproverIds] = useState<number[]>([]);
  const [policy, setPolicy] = useState<'any' | 'all'>('any');
  const [requestNote, setRequestNote] = useState('');
  const [decisionNote, setDecisionNote] = useState('');
  // A stale cache entry or an older test fixture may predate the approval
  // object; the panel then renders nothing instead of crashing the slideover.
  if (!approval) return null;

  const toggleApprover = (userId: number, checked: boolean) => {
    setApproverIds((current) =>
      checked ? [...new Set([...current, userId])] : current.filter((id) => id !== userId),
    );
  };

  const submitRequest = () => {
    if (approverIds.length === 0) return;
    requestApproval.mutate(
      {
        taskId: detail.id,
        payload: {
          approver_ids: approverIds,
          policy,
          note: requestNote.trim() || null,
          expected_version: detail.version,
        },
      },
      {
        onSuccess: () => {
          setFormOpen(false);
          setApproverIds([]);
          setRequestNote('');
          toast.success('Approval requested');
        },
        onError: (error) => toast.error(errorMessage(error)),
      },
    );
  };

  const submitDecision = (decision: ApprovalDecisionPayload['decision']) => {
    decideApproval.mutate(
      {
        taskId: detail.id,
        payload: {
          decision,
          note: decisionNote.trim() || null,
          expected_version: detail.version,
        },
      },
      {
        onSuccess: () => {
          setDecisionNote('');
          toast.success(decision === 'approved' ? 'Approved' : 'Decision recorded');
        },
        onError: (error) => toast.error(errorMessage(error)),
      },
    );
  };

  const submitCancel = () => {
    cancelApproval.mutate(
      {
        taskId: detail.id,
        payload: { note: decisionNote.trim() || null, expected_version: detail.version },
      },
      {
        onSuccess: () => {
          setDecisionNote('');
          toast.success('Approval cancelled');
        },
        onError: (error) => toast.error(errorMessage(error)),
      },
    );
  };

  return (
    <section aria-label="Approval" className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-section-title text-fg">Approval</h3>
        <Badge variant={STATE_VARIANTS[approval.state]}>{STATE_LABELS[approval.state]}</Badge>
        {approval.policy !== null && approval.state === 'pending' ? (
          <span className="text-small text-fg-muted">
            {approval.policy === 'all' ? 'All approvers must agree' : 'Any approver decides'}
          </span>
        ) : null}
        {approval.state !== 'pending' && !readOnly ? (
          <Button type="button" size="sm" variant="secondary" onClick={() => setFormOpen(true)}>
            {approval.state === 'not_required' ? 'Request approval' : 'Request again'}
          </Button>
        ) : null}
      </div>

      {approval.requested_at != null ? (
        <p className="text-small text-fg-muted">
          Requested by {approval.requested_by?.display_name ?? 'a removed user'} ·{' '}
          {new Date(approval.requested_at).toLocaleString()} · round {approval.round}
        </p>
      ) : null}

      {(approval.approvers ?? []).length > 0 ? (
        <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
          {(approval.approvers ?? []).map((entry) => (
            <li
              key={entry.user.id}
              className="flex flex-wrap items-center gap-2 px-3 py-2 text-small"
            >
              <span className="font-medium text-fg">{entry.user.display_name}</span>
              <Badge
                variant={
                  entry.decision === 'approved'
                    ? 'success'
                    : entry.decision === 'pending'
                      ? 'neutral'
                      : 'danger'
                }
              >
                {DECISION_LABELS[entry.decision] ?? entry.decision}
              </Badge>
              {entry.decision_note ? (
                <span className="text-fg-muted">{entry.decision_note}</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}

      {approval.decision_note !== null && approval.state !== 'pending' ? (
        <p className="text-small text-fg">
          Decision note: <span className="text-fg-muted">{approval.decision_note}</span>
        </p>
      ) : null}

      {!readOnly && (approval.can_decide || approval.can_cancel) ? (
        <div className="space-y-2 rounded-lg border border-border p-3">
          <FormField
            id="approval-decision-note"
            label="Decision note (optional)"
            type="textarea"
            rows={2}
            value={decisionNote}
            onChange={(value) => setDecisionNote(value)}
          />
          <div className="flex flex-wrap gap-2">
            {approval.can_decide ? (
              <>
                <Button
                  type="button"
                  size="sm"
                  onClick={() => submitDecision('approved')}
                  disabled={decideApproval.isPending}
                >
                  Approve
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => submitDecision('changes_requested')}
                  disabled={decideApproval.isPending}
                >
                  Request changes
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="danger"
                  onClick={() => submitDecision('rejected')}
                  disabled={decideApproval.isPending}
                >
                  Reject
                </Button>
              </>
            ) : null}
            {approval.can_cancel ? (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={submitCancel}
                disabled={cancelApproval.isPending}
              >
                Cancel request
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}

      {formOpen ? (
        <div className="space-y-3 rounded-lg border border-border p-3">
          <fieldset className="space-y-1.5">
            <legend className="text-small font-medium text-fg">Approvers</legend>
            {members.length === 0 ? (
              <p className="text-small text-fg-muted">No project members available.</p>
            ) : (
              members
                // Viewers are read-only, so they cannot be approvers.
                .filter((member) => member.role !== 'viewer')
                .map((member) => (
                  <CheckboxField
                    key={member.user_id}
                    id={`approval-approver-${member.user_id}`}
                    label={`${member.display_name} (${member.role})`}
                    checked={approverIds.includes(member.user_id)}
                    onChange={(checked) => toggleApprover(member.user_id, checked)}
                  />
                ))
            )}
          </fieldset>
          <SelectField
            id="approval-policy"
            label="Policy"
            value={policy}
            onChange={(value) => setPolicy(value === 'all' ? 'all' : 'any')}
            options={[
              { value: 'any', label: 'Any approver decides' },
              { value: 'all', label: 'All approvers must agree' },
            ]}
          />
          <FormField
            id="approval-request-note"
            label="Message (optional)"
            type="textarea"
            rows={2}
            value={requestNote}
            onChange={(value) => setRequestNote(value)}
          />
          <div className="flex justify-end gap-2">
            <Button type="button" size="sm" variant="ghost" onClick={() => setFormOpen(false)}>
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              onClick={submitRequest}
              disabled={approverIds.length === 0 || requestApproval.isPending}
            >
              Send request
            </Button>
          </div>
        </div>
      ) : null}

      {(approval.history ?? []).length > 0 ? (
        <details className="text-small">
          <summary className="cursor-pointer text-fg-muted">
            History ({(approval.history ?? []).length})
          </summary>
          <ol className="mt-2 space-y-1">
            {(approval.history ?? []).map((entry) => (
              <li key={entry.id} className="text-fg-muted">
                <span className="text-fg">{entry.action.replaceAll('_', ' ')}</span>
                {entry.actor ? ` by ${entry.actor.display_name}` : ''}
                {entry.note ? ` -- ${entry.note}` : ''}{' '}
                <span className="text-caption">{new Date(entry.created_at).toLocaleString()}</span>
              </li>
            ))}
          </ol>
        </details>
      ) : null}
    </section>
  );
}

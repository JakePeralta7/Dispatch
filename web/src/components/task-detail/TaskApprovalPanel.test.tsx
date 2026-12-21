/** Approval panel (EAB-103): state, approvers, actions and history. */

import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { createQueryClient, type TaskDetailRead } from '../../api/hooks';
import { TaskApprovalPanel } from './TaskApprovalPanel';

const MEMBERS = [
  {
    user_id: 7,
    username: 'approver',
    display_name: 'Alice Approver',
    role: 'member' as const,
    created_at: '2026-01-01T00:00:00Z',
  },
  {
    user_id: 8,
    username: 'other',
    display_name: 'Bob Other',
    role: 'member' as const,
    created_at: '2026-01-01T00:00:00Z',
  },
];

function detail(overrides: Partial<TaskDetailRead['approval']> = {}): TaskDetailRead {
  return {
    id: 42,
    project_id: 1,
    version: 7,
    approval: {
      task_id: 42,
      state: 'pending',
      policy: 'all',
      round: 1,
      requested_by: { id: 1, username: 'owner', display_name: 'Owner One' },
      requested_at: '2026-01-01T00:00:00Z',
      decided_by: null,
      decided_at: null,
      decision_note: null,
      approvers: [
        {
          user: { id: 7, username: 'approver', display_name: 'Alice Approver' },
          decision: 'approved',
          decided_at: '2026-01-01T01:00:00Z',
          decision_note: 'Looks good',
        },
        {
          user: { id: 8, username: 'other', display_name: 'Bob Other' },
          decision: 'pending',
          decided_at: null,
          decision_note: null,
        },
      ],
      my_decision: 'pending',
      can_decide: true,
      can_cancel: true,
      version: 7,
      history: [
        {
          id: 3,
          action: 'requested',
          state: 'pending',
          actor: { id: 1, username: 'owner', display_name: 'Owner One' },
          note: 'Please sign off',
          policy: 'all',
          approver_ids: [7, 8],
          created_at: '2026-01-01T00:00:00Z',
        },
      ],
      ...overrides,
    },
  } as unknown as TaskDetailRead;
}

function renderPanel(value: TaskDetailRead, readOnly = false) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <TaskApprovalPanel projectId={1} detail={value} members={MEMBERS} readOnly={readOnly} />
    </QueryClientProvider>,
  );
}

describe('TaskApprovalPanel', () => {
  it('shows state, approver votes, actions and history', () => {
    renderPanel(detail());
    expect(screen.getByRole('heading', { name: 'Approval' })).toBeInTheDocument();
    expect(screen.getAllByText('Pending').length).toBeGreaterThan(0);
    expect(screen.getByText('All approvers must agree')).toBeInTheDocument();
    expect(screen.getByText('Alice Approver')).toBeInTheDocument();
    expect(screen.getByText('Looks good')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Approve' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request changes' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reject' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cancel request' })).toBeInTheDocument();
    expect(screen.getByText(/History \(1\)/)).toBeInTheDocument();
    expect(screen.getByText('Please sign off', { exact: false })).toBeInTheDocument();
  });

  it('offers a new request when no approval exists', () => {
    renderPanel(
      detail({
        state: 'not_required',
        approvers: [],
        history: [],
        policy: null,
        can_decide: false,
        can_cancel: false,
      }),
    );
    expect(screen.getByText('Not requested')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request approval' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  });

  it('hides write actions from read-only viewers', () => {
    renderPanel(detail({ state: 'approved', can_decide: false, can_cancel: false }), true);
    expect(screen.getAllByText('Approved').length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: 'Request again' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
  });
});

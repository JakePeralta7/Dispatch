import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ProjectMemberRead, TaskDetailRead } from '../../api/hooks';
import { TaskDetailAssignees } from './TaskDetailAssignees';

const TODO = {
  id: 10,
  name: 'Todo',
  color: null,
  position_key: 'a',
  category: 'todo' as const,
  wip_limit: null,
  is_default: true,
};

const ALICE = { id: 1, username: 'alice', display_name: 'Alice Admin' };
const BOB = { id: 2, username: 'bob', display_name: 'Bob Builder' };

const MEMBERS: ProjectMemberRead[] = [
  {
    user_id: 1,
    username: 'alice',
    display_name: 'Alice Admin',
    role: 'owner',
    created_at: '2026-01-01T00:00:00Z',
  },
  {
    user_id: 2,
    username: 'bob',
    display_name: 'Bob Builder',
    role: 'member',
    created_at: '2026-01-01T00:00:00Z',
  },
  {
    user_id: 3,
    username: 'carol',
    display_name: 'Carol Coder',
    role: 'member',
    created_at: '2026-01-01T00:00:00Z',
  },
];

const DETAIL: TaskDetailRead = {
  id: 42,
  key: 'DSP-42',
  task_number: 42,
  project_id: 1,
  workspace_id: 1,
  board_id: 7,
  parent_task_id: null,
  approval_state: 'not_required',
  approval_pending: false,
  approval_approver_ids: [],
  my_approval_decision: null,
  approval: {
    task_id: 42,
    state: 'not_required',
    policy: null,
    round: 0,
    requested_by: null,
    requested_at: null,
    decided_by: null,
    decided_at: null,
    decision_note: null,
    approvers: [],
    my_decision: null,
    can_decide: false,
    can_cancel: false,
    version: 3,
    history: [],
  },
  title: 'Task',
  description_json: null,
  description_text: '',
  priority: 'none',
  status: TODO,
  status_id: TODO.id,
  assignee: BOB,
  assignee_id: BOB.id,
  assignees: [
    { user: BOB, is_primary: true },
    { user: ALICE, is_primary: false },
  ],
  creator_id: 1,
  due_date: null,
  start_date: null,
  estimate: null,
  completed_at: null,
  position_key: 'p1',
  version: 3,
  custom_fields: null,
  custom_field_values: [],
  subtask_total: 0,
  subtask_done: 0,
  subtasks: [],
  attachment_count: 0,
  time_tracked_seconds: 0,
  is_milestone: false,
  is_blocked: false,
  blocked_by_count: 0,
  blocks_count: 0,
  reminder_lead_minutes: null,
  tag_ids: [],
  tags: [],
  watcher_ids: [],
  watchers: [],
  relations: [],
  watching: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function renderAssignees(patchDetail = vi.fn(), readOnly = false) {
  render(
    <TaskDetailAssignees
      detail={DETAIL}
      members={MEMBERS}
      readOnly={readOnly}
      patchDetail={patchDetail}
    />,
  );
  return patchDetail;
}

describe('TaskDetailAssignees', () => {
  it('marks exactly the primary assignee and lists every assigned person', () => {
    renderAssignees();
    expect(screen.getByText('Primary')).toBeInTheDocument();
    expect(screen.getAllByText('Bob Builder').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Alice Admin').length).toBeGreaterThan(0);
    expect(screen.queryByText('Carol Coder')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Primary assignee')).toHaveValue('2');
  });

  it('makes a co-assignee primary through the versioned patch path', () => {
    const patchDetail = renderAssignees();
    fireEvent.click(screen.getByRole('button', { name: 'Make Alice Admin the primary assignee' }));
    expect(patchDetail).toHaveBeenCalledWith({ assignee_id: 1 });
  });

  it('removes the primary and promotes the next assignee', () => {
    const patchDetail = renderAssignees();
    fireEvent.click(screen.getByRole('button', { name: 'Remove Bob Builder' }));
    expect(patchDetail).toHaveBeenCalledWith({ assignees: [1], assignee_id: 1 });
  });

  it('changes the primary through the primary select', () => {
    const patchDetail = renderAssignees();
    fireEvent.change(screen.getByLabelText('Primary assignee'), { target: { value: '1' } });
    expect(patchDetail).toHaveBeenCalledWith({ assignee_id: 1 });
  });

  it('removes a co-assignee without changing the primary', () => {
    const patchDetail = renderAssignees();
    fireEvent.click(screen.getByRole('button', { name: 'Remove Alice Admin' }));
    expect(patchDetail).toHaveBeenCalledWith({ assignees: [2], assignee_id: 2 });
  });

  it('is read-only for viewers', () => {
    renderAssignees(vi.fn(), true);
    expect(screen.getByRole('button', { name: 'Remove Bob Builder' })).toBeDisabled();
    expect(screen.getByLabelText('Add assignees')).toHaveAttribute('aria-disabled', 'true');
  });
});

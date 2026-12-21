import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { TaskRead } from '../../api/hooks';
import {
  ApprovalBadge,
  AssigneeChip,
  assigneeNames,
  BlockedBadge,
  MilestoneBadge,
} from './taskBits';

const STATUS = {
  id: 10,
  name: 'Todo',
  color: null,
  position_key: 'a',
  category: 'todo' as const,
  wip_limit: null,
  is_default: true,
};

function makeTask(overrides: Partial<TaskRead> = {}): TaskRead {
  return {
    id: 1,
    key: 'DSP-1',
    task_number: 1,
    project_id: 1,
    workspace_id: 1,
    approval_state: 'not_required',
    approval_pending: false,
    approval_approver_ids: [],
    my_approval_decision: null,
    board_id: 7,
    parent_task_id: null,
    title: 'Task',
    description_json: null,
    description_text: '',
    priority: 'none',
    status: STATUS,
    status_id: STATUS.id,
    assignee: null,
    assignee_id: null,
    assignees: [],
    creator_id: 1,
    due_date: null,
    start_date: null,
    estimate: null,
    completed_at: null,
    position_key: 'p1',
    version: 1,
    custom_fields: null,
    subtask_total: 0,
    subtask_done: 0,
    attachment_count: 0,
    time_tracked_seconds: 0,
    tag_ids: [],
    watching: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    is_milestone: false,
    is_blocked: false,
    blocked_by_count: 0,
    blocks_count: 0,
    reminder_lead_minutes: null,
    ...overrides,
  };
}

const PEOPLE = [
  { user: { id: 1, username: 'alice', display_name: 'Alice Admin' }, is_primary: true },
  { user: { id: 2, username: 'bob', display_name: 'Bob Builder' }, is_primary: false },
  { user: { id: 3, username: 'carol', display_name: 'Carol Coder' }, is_primary: false },
  { user: { id: 4, username: 'dave', display_name: 'Dave Debugger' }, is_primary: false },
];

describe('dependency badges', () => {
  it('renders a milestone badge only for milestones', () => {
    const { rerender } = render(<MilestoneBadge task={makeTask()} />);
    expect(screen.queryByText('Milestone')).toBeNull();
    rerender(<MilestoneBadge task={makeTask({ is_milestone: true })} />);
    expect(screen.getByText('Milestone')).toBeInTheDocument();
  });

  it('renders a blocked badge with the blocker count only when blocked', () => {
    const { rerender } = render(<BlockedBadge task={makeTask()} />);
    expect(screen.queryByText('Blocked')).toBeNull();
    rerender(<BlockedBadge task={makeTask({ is_blocked: true, blocked_by_count: 2 })} />);
    expect(screen.getByText('Blocked')).toBeInTheDocument();
    expect(screen.getByTitle('2 dependency relations')).toBeInTheDocument();
  });
});

describe('assignee display', () => {
  it('stacks avatars primary first and overflows with +N', () => {
    render(<AssigneeChip task={makeTask({ assignees: PEOPLE })} />);
    const group = screen.getByRole('img', {
      name: 'Assigned to Alice Admin, Bob Builder, Carol Coder, Dave Debugger',
    });
    expect(group).toBeInTheDocument();
    expect(screen.getByText('+1')).toBeInTheDocument();
    expect(screen.getByTitle('Alice Admin (primary)')).toBeInTheDocument();
  });

  it('joins every display name for the list column', () => {
    expect(assigneeNames(makeTask({ assignees: PEOPLE }))).toBe(
      'Alice Admin, Bob Builder, Carol Coder, Dave Debugger',
    );
  });

  it('falls back to the legacy single assignee when the set is absent', () => {
    const task = makeTask({
      assignee: { id: 9, username: 'legacy', display_name: 'Legacy User' },
      assignee_id: 9,
    });
    // A stale cache entry fetched before the API returned the set.
    delete (task as Partial<TaskRead>).assignees;
    expect(assigneeNames(task)).toBe('Legacy User');
    render(<AssigneeChip task={task} />);
    expect(screen.getByRole('img', { name: 'Assigned to Legacy User' })).toBeInTheDocument();
  });
});

describe('ApprovalBadge', () => {
  it('renders nothing without an approval and a state badge otherwise', () => {
    const { container, rerender } = render(<ApprovalBadge task={makeTask()} />);
    expect(container).toBeEmptyDOMElement();

    rerender(
      <ApprovalBadge task={makeTask({ approval_state: 'pending', approval_pending: true })} />,
    );
    expect(screen.getByText('Approval pending')).toBeInTheDocument();

    rerender(<ApprovalBadge task={makeTask({ approval_state: 'changes_requested' })} />);
    expect(screen.getByText('Changes requested')).toBeInTheDocument();

    rerender(<ApprovalBadge task={makeTask({ approval_state: 'rejected' })} />);
    expect(screen.getByText('Approval rejected')).toBeInTheDocument();

    rerender(<ApprovalBadge task={makeTask({ approval_state: 'approved' })} />);
    expect(screen.getByText('Approved')).toBeInTheDocument();
  });
});

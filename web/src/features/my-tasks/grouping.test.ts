import { describe, expect, it } from 'vitest';
import type { TaskRead } from '../../api/hooks';
import { addDaysISO } from '../shared/dates';
import { groupMyTasks } from './grouping';

function makeTask(overrides: Partial<TaskRead>): TaskRead {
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
    status: {
      id: 10,
      name: 'Todo',
      color: null,
      position_key: 'k10',
      category: 'todo',
      wip_limit: null,
      is_default: true,
    },
    status_id: 10,
    assignee: null,
    assignee_id: 5,
    assignees: [
      { user: { id: 5, username: 'user5', display_name: 'User Five' }, is_primary: true },
    ],
    creator_id: 1,
    due_date: null,
    start_date: null,
    estimate: null,
    reminder_lead_minutes: null,
    completed_at: null,
    position_key: 'p1',
    version: 1,
    custom_fields: null,
    is_milestone: false,
    is_blocked: false,
    blocked_by_count: 0,
    blocks_count: 0,
    subtask_total: 0,
    subtask_done: 0,
    attachment_count: 0,
    time_tracked_seconds: 0,
    tag_ids: [],
    watching: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

describe('addDaysISO', () => {
  it('crosses month and year boundaries', () => {
    expect(addDaysISO('2026-12-30', 7)).toBe('2027-01-06');
    expect(addDaysISO('2026-03-10', 0)).toBe('2026-03-10');
  });
});

describe('groupMyTasks', () => {
  const today = '2026-03-10';

  it('buckets by due date with inclusive week boundary', () => {
    const groups = groupMyTasks(
      [
        makeTask({ id: 1, due_date: '2026-03-09' }),
        makeTask({ id: 2, due_date: '2026-03-10' }),
        makeTask({ id: 3, due_date: '2026-03-17' }),
        makeTask({ id: 4, due_date: '2026-03-18' }),
        makeTask({ id: 5, due_date: null }),
        makeTask({ id: 6, due_date: '2026-03-11' }),
      ],
      today,
    );
    expect(groups.map((g) => [g.id, g.label, g.tasks.map((t) => t.id)])).toEqual([
      ['overdue', 'Overdue', [1]],
      ['today', 'Today', [2]],
      ['week', 'This week', [6, 3]],
      ['later', 'Later', [4]],
      ['nodate', 'No date', [5]],
    ]);
  });

  it('excludes completed tasks (done category or completed_at)', () => {
    const doneStatus = {
      id: 30,
      name: 'Done',
      color: null,
      position_key: 'k30',
      category: 'done' as const,
      wip_limit: null,
      is_default: false,
    };
    const groups = groupMyTasks(
      [
        makeTask({ id: 1, due_date: '2026-03-01', status: doneStatus, status_id: 30 }),
        makeTask({ id: 2, due_date: '2026-03-01', completed_at: '2026-03-02T00:00:00Z' }),
        makeTask({ id: 3, due_date: '2026-03-01' }),
      ],
      today,
    );
    expect(groups[0]?.tasks.map((t) => t.id)).toEqual([3]);
  });

  it('sorts within a bucket by due date then task number', () => {
    const groups = groupMyTasks(
      [
        makeTask({ id: 2, task_number: 9, due_date: '2026-03-01' }),
        makeTask({ id: 1, task_number: 3, due_date: '2026-03-01' }),
        makeTask({ id: 3, task_number: 1, due_date: '2026-02-01' }),
      ],
      today,
    );
    expect(groups[0]?.tasks.map((t) => t.id)).toEqual([3, 1, 2]);
  });
});

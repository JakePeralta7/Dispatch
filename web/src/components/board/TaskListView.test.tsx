import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ProjectCustomFieldRead, TaskRead } from '../../api/hooks';
import { TaskListView } from './TaskListView';

function status(id: number, name: string, category: 'todo' | 'in_progress' | 'done') {
  return {
    id,
    name,
    color: null,
    position_key: String(id),
    category,
    wip_limit: null,
    is_default: id === 10,
  };
}

const TODO = status(10, 'Todo', 'todo');
const DOING = status(20, 'In Progress', 'in_progress');

function task(overrides: Partial<TaskRead> = {}): TaskRead {
  const taskStatus = overrides.status ?? TODO;
  return {
    id: 1,
    key: 'DSP-1',
    task_number: 1,
    project_id: 1,
    workspace_id: 1,
    board_id: 7,
    parent_task_id: null,
    approval_state: 'not_required',
    approval_pending: false,
    approval_approver_ids: [],
    my_approval_decision: null,
    title: 'Fix login',
    description_json: null,
    description_text: '',
    priority: 'high',
    status: taskStatus,
    status_id: taskStatus.id,
    assignee: null,
    assignee_id: null,
    assignees: [],
    blocked_by_count: 0,
    blocks_count: 0,
    is_blocked: false,
    is_milestone: false,
    reminder_lead_minutes: null,
    creator_id: 1,
    due_date: null,
    start_date: null,
    estimate: null,
    completed_at: null,
    position_key: 'p1',
    version: 1,
    custom_fields: null,
    custom_field_values: [],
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

const FIELD: ProjectCustomFieldRead = {
  project_id: 1,
  field: {
    id: 5,
    workspace_id: 1,
    name: 'Sprint',
    field_type: 'text',
    description: null,
    options: [],
    is_archived: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
  is_required: false,
  default_value: null,
  position_key: 'a',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function renderList(overrides: Partial<Parameters<typeof TaskListView>[0]> = {}) {
  const onVisibleColumnsChange = vi.fn();
  const onGroupByChange = vi.fn();
  const props = {
    tasks: [
      task({ id: 1 }),
      task({ id: 2, key: 'DSP-2', title: 'Ship it', status: DOING, status_id: 20 }),
    ],
    loading: false,
    selectedTaskId: null,
    onSelectTask: vi.fn(),
    filtersActive: false,
    onClearFilters: vi.fn(),
    canCreate: true,
    onCreateTask: vi.fn(),
    fields: [FIELD],
    groupBy: 'status' as string | null,
    onGroupByChange,
    visibleColumns: ['title', 'status'] as string[],
    onVisibleColumnsChange,
    ...overrides,
  };
  render(<TaskListView {...props} />);
  return { onVisibleColumnsChange, onGroupByChange };
}

describe('TaskListView views', () => {
  it('renders one section per group and only the pinned columns', () => {
    renderList();
    expect(screen.getByRole('heading', { name: /Todo/ })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /In Progress/ })).toBeInTheDocument();
    // Both desktop table and mobile card render the row text.
    expect(screen.getAllByText('Fix login').length).toBeGreaterThan(0);
    const table = screen.getAllByRole('table')[0] as HTMLElement;
    expect(within(table).getByRole('columnheader', { name: 'Title' })).toBeInTheDocument();
    expect(within(table).queryByRole('columnheader', { name: 'Key' })).not.toBeInTheDocument();
    expect(within(table).queryByRole('columnheader', { name: 'Sprint' })).not.toBeInTheDocument();
  });

  it('adds a column through the picker and changes grouping', () => {
    const { onVisibleColumnsChange, onGroupByChange } = renderList();
    fireEvent.click(screen.getByLabelText('Key column'));
    expect(onVisibleColumnsChange).toHaveBeenCalledWith(['title', 'status', 'key']);
    fireEvent.change(screen.getByLabelText('Group by'), { target: { value: 'priority' } });
    expect(onGroupByChange).toHaveBeenCalledWith('priority');
    fireEvent.change(screen.getByLabelText('Group by'), { target: { value: '' } });
    expect(onGroupByChange).toHaveBeenLastCalledWith(null);
  });

  it('falls back to the default columns for a stale allowlist', () => {
    renderList({ visibleColumns: ['field:999'] });
    const table = screen.getAllByRole('table')[0] as HTMLElement;
    expect(within(table).getByRole('columnheader', { name: 'Key' })).toBeInTheDocument();
    expect(within(table).getByRole('columnheader', { name: 'Title' })).toBeInTheDocument();
  });

  it('shows every enabled field in the default column set', () => {
    renderList({ visibleColumns: [] });
    const table = screen.getAllByRole('table')[0] as HTMLElement;
    expect(within(table).getByRole('columnheader', { name: 'Sprint' })).toBeInTheDocument();
    expect(within(table).getByRole('columnheader', { name: 'Key' })).toBeInTheDocument();
  });
});

import { describe, expect, it } from 'vitest';
import type {
  ProjectCustomFieldRead,
  SavedFilterRead,
  StatusSummary,
  TaskRead,
} from '../api/types';
import {
  applySavedViewToSearchParams,
  BASE_LIST_COLUMNS,
  buildTaskGroupQuery,
  columnLabel,
  defaultVisibleColumns,
  effectiveVisibleColumns,
  groupTasks,
  parseGroupBy,
  parseProjectView,
  parseVisibleColumns,
  savedSortValue,
  visibleColumnsParam,
} from './saved-views';

function status(id: number, name: string): StatusSummary {
  return {
    id,
    name,
    color: null,
    position_key: 'a',
    category: 'todo',
    wip_limit: null,
    is_default: false,
  };
}

const TODO = status(10, 'Todo');
const DOING = status(20, 'Doing');

function makeTask(overrides: Partial<TaskRead> = {}): TaskRead {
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
    priority: 'none',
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

function projectField(id: number, name: string): ProjectCustomFieldRead {
  return {
    project_id: 1,
    field: {
      id,
      workspace_id: 1,
      name,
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
}

const FIELDS = [projectField(5, 'Sprint'), projectField(6, 'Owner')];

function savedView(overrides: Partial<SavedFilterRead> = {}): SavedFilterRead {
  return {
    id: 1,
    name: 'Mine',
    project_id: 1,
    criteria: {},
    layout: 'list',
    sort: null,
    group_by: null,
    visible_columns: [],
    sharing: 'private',
    owner_id: 1,
    owner_display_name: 'Owner',
    is_default: false,
    version: 1,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

describe('group_by codec', () => {
  it('keeps the legacy bare field id and normalises it', () => {
    expect(parseGroupBy('3')).toBe('field:3');
    expect(parseGroupBy('field:3')).toBe('field:3');
    expect(parseGroupBy('status')).toBe('status');
    expect(parseGroupBy('bogus')).toBeNull();
    expect(parseGroupBy('0')).toBeNull();
    expect(parseGroupBy('')).toBeNull();
    expect(parseGroupBy(null)).toBeNull();
  });

  it('builds the server replay suffix', () => {
    expect(buildTaskGroupQuery(null)).toBe('');
    expect(buildTaskGroupQuery('field:3')).toBe('&group_by=field%3A3');
    expect(buildTaskGroupQuery('status')).toBe('&group_by=status');
  });
});

describe('view and column codecs', () => {
  it('parses only known views', () => {
    expect(parseProjectView('calendar')).toBe('calendar');
    expect(parseProjectView('list')).toBe('list');
    expect(parseProjectView('timeline')).toBe('timeline');
    expect(parseProjectView('gantt')).toBeNull();
    expect(parseProjectView(null)).toBeNull();
  });

  it('round-trips every rendered base column through the URL codec', () => {
    const ids = BASE_LIST_COLUMNS.map((column) => column.id);
    expect(parseVisibleColumns(visibleColumnsParam(ids))).toEqual(ids);
  });

  it('validates and dedupes visible columns', () => {
    expect(parseVisibleColumns('key,title,field:5,key,bogus,,status')).toEqual([
      'key',
      'title',
      'field:5',
      'status',
    ]);
    expect(parseVisibleColumns(null)).toEqual([]);
    expect(visibleColumnsParam(['key', 'title'])).toBe('key,title');
  });

  it('falls back to the default columns plus enabled fields', () => {
    const defaults = defaultVisibleColumns(FIELDS);
    expect(defaults).toContain('key');
    expect(defaults).toContain('field:5');
    expect(defaults).toContain('field:6');
    expect(effectiveVisibleColumns([], FIELDS)).toEqual(defaults);
    expect(effectiveVisibleColumns(['title'], FIELDS)).toEqual(['title']);
    expect(columnLabel('field:5', FIELDS)).toBe('Sprint');
    expect(columnLabel('priority', FIELDS)).toBe('Priority');
  });
});

describe('groupTasks', () => {
  it('groups by status in first-seen order', () => {
    const tasks = [
      makeTask({ id: 1, status: DOING, status_id: 20 }),
      makeTask({ id: 2, status: TODO, status_id: 10 }),
      makeTask({ id: 3, status: DOING, status_id: 20 }),
    ];
    const groups = groupTasks(tasks, 'status');
    expect(groups.map((group) => group.label)).toEqual(['Doing', 'Todo']);
    expect(groups[0]?.tasks.map((task) => task.id)).toEqual([1, 3]);
  });

  it('groups by assignee with an unassigned bucket', () => {
    const tasks = [
      makeTask({
        id: 1,
        assignee_id: 9,
        assignee: { id: 9, username: 'bob', display_name: 'Bob' },
      }),
      makeTask({ id: 2 }),
    ];
    const groups = groupTasks(tasks, 'assignee');
    expect(groups.map((group) => group.label)).toEqual(['Bob', 'Unassigned']);
  });

  it('groups due dates into ordered buckets', () => {
    const tasks = [
      makeTask({ id: 1, due_date: '2026-01-10' }),
      makeTask({ id: 2, due_date: '2026-01-01' }),
      makeTask({ id: 3, due_date: '2026-01-05' }),
      makeTask({ id: 4 }),
    ];
    const groups = groupTasks(tasks, 'due_date', [], '2026-01-05');
    expect(groups.map((group) => group.label)).toEqual([
      'This week',
      'Overdue',
      'Today',
      'No due date',
    ]);
  });

  it('groups custom fields through the field grouping helper', () => {
    const tasks = [
      makeTask({ id: 1, custom_field_values: [{ field_id: 5, value: 'beta' }] }),
      makeTask({ id: 2, custom_field_values: [{ field_id: 5, value: 'alpha' }] }),
      makeTask({ id: 3, custom_field_values: [] }),
    ];
    const groups = groupTasks(tasks, 'field:5', FIELDS);
    expect(groups.map((group) => group.label)).toEqual(['alpha', 'beta', 'No value']);
  });

  it('returns no groups when ungrouped', () => {
    expect(groupTasks([makeTask()], null)).toEqual([]);
  });
});

describe('saved view application', () => {
  it('materialises every view field into search params', () => {
    const params = new URLSearchParams('task=7&view=board');
    const next = applySavedViewToSearchParams(
      params,
      savedView({
        layout: 'calendar',
        sort: 'priority:desc',
        group_by: 'status',
        visible_columns: ['key', 'title'],
        criteria: { priority: ['high'], q: 'login' },
      }),
    );
    expect(next.get('view')).toBe('calendar');
    expect(next.get('sort')).toBe('priority:desc');
    expect(next.get('group_by')).toBe('status');
    expect(next.get('columns')).toBe('key,title');
    expect(next.get('priority')).toBe('high');
    expect(next.get('q')).toBe('login');
    expect(next.get('task')).toBe('7');
  });

  it('materialises a timeline layout into the view param', () => {
    const next = applySavedViewToSearchParams(
      new URLSearchParams('view=board'),
      savedView({ layout: 'timeline', group_by: 'assignee' }),
    );
    expect(next.get('view')).toBe('timeline');
    expect(next.get('group_by')).toBe('assignee');
  });

  it('maps a field sort onto custom_sort and clears stale params', () => {
    const params = new URLSearchParams(
      'sort=title:asc&custom_sort=3:desc&group_by=status&columns=x',
    );
    const next = applySavedViewToSearchParams(
      params,
      savedView({ layout: 'board', sort: 'field:7:asc', group_by: null, visible_columns: [] }),
    );
    expect(next.get('sort')).toBeNull();
    expect(next.get('custom_sort')).toBe('7:asc');
    expect(next.get('group_by')).toBeNull();
    expect(next.get('columns')).toBeNull();
    expect(next.get('view')).toBeNull();
  });

  it('preserves a legacy criteria custom_sort when the view has no sort', () => {
    const next = applySavedViewToSearchParams(
      new URLSearchParams(),
      savedView({ sort: null, criteria: { custom_sort: '3:desc' } }),
    );
    expect(next.get('custom_sort')).toBe('3:desc');
    expect(next.get('sort')).toBeNull();
  });

  it('lets an explicit view sort replace the criteria custom_sort', () => {
    const plain = applySavedViewToSearchParams(
      new URLSearchParams('custom_sort=3:desc'),
      savedView({ sort: 'priority:asc', criteria: { custom_sort: '3:desc' } }),
    );
    expect(plain.get('sort')).toBe('priority:asc');
    expect(plain.get('custom_sort')).toBeNull();
    const field = applySavedViewToSearchParams(
      new URLSearchParams('sort=title:asc'),
      savedView({ sort: 'field:7:desc', criteria: {} }),
    );
    expect(field.get('sort')).toBeNull();
    expect(field.get('custom_sort')).toBe('7:desc');
  });

  it('derives the saved sort string from the sort controls', () => {
    expect(savedSortValue(null, null)).toBeNull();
    expect(savedSortValue({ field: 'title', direction: 'asc' }, null)).toBe('title:asc');
    expect(savedSortValue({ field: 'title', direction: 'asc' }, '3:desc')).toBe('field:3:desc');
  });
});

import { describe, expect, it } from 'vitest';
import type { CustomFieldRead, StatusCategory, StatusSummary, TaskRead } from '../api/hooks';
import type { BoardColumn } from './board/board';
import {
  applyFiltersToSearchParams,
  buildTaskFilterQuery,
  buildTaskSortQuery,
  criteriaFromFilters,
  defaultSortDirection,
  EMPTY_FILTERS,
  FILTER_PARAM_NAMES,
  filterBoardColumns,
  filtersFromCriteria,
  filtersFromSearchParams,
  isEmptyFilters,
  type ProjectTaskFilters,
  parseTaskSort,
  taskMatchesFilters,
  taskSortParam,
} from './project-filters';
import { DUE_VALUES, STATUS_CATEGORIES } from './task-vocabulary';

function status(id: number, name: string, category: StatusCategory): StatusSummary {
  return { id, name, color: null, position_key: 'a', category, wip_limit: null, is_default: false };
}

const TODO = status(10, 'Todo', 'todo');
const DOING = status(20, 'In Progress', 'in_progress');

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
    description_text: 'the auth token',
    priority: 'none',
    status: taskStatus,
    status_id: taskStatus.id,
    assignee: null,
    assignee_id: 42,
    assignees: [
      { user: { id: 42, username: 'user42', display_name: 'User 42' }, is_primary: true },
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

function filters(patch: Partial<ProjectTaskFilters> = {}): ProjectTaskFilters {
  return { ...EMPTY_FILTERS, ...patch };
}

function customField(
  overrides: Partial<CustomFieldRead> & Pick<CustomFieldRead, 'id' | 'field_type'>,
): CustomFieldRead {
  return {
    workspace_id: 1,
    name: 'Field',
    description: null,
    options: [],
    is_archived: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

describe('criteria round-trip', () => {
  it('serialises only non-empty criteria and parses them back', () => {
    const value = filters({
      statusIds: [10, 20],
      statusCategory: 'todo',
      assigneeId: 'me',
      tagIds: [5],
      due: 'overdue',
      q: ' login ',
    });
    const criteria = criteriaFromFilters(value);
    expect(criteria).toEqual({
      status_ids: [10, 20],
      status_category: 'todo',
      assignee_id: 'me',
      tag_ids: [5],
      due: 'overdue',
      q: 'login',
    });
    expect(filtersFromCriteria(criteria)).toEqual({ ...value, q: 'login' });
    expect(criteriaFromFilters(EMPTY_FILTERS)).toEqual({});
    expect(isEmptyFilters(EMPTY_FILTERS)).toBe(true);
    expect(isEmptyFilters(value)).toBe(false);
  });

  it('builds the server replay query with repeatable params', () => {
    expect(buildTaskFilterQuery(EMPTY_FILTERS)).toBe('');
    const query = buildTaskFilterQuery(
      filters({ statusIds: [10, 20], tagIds: [5, 6], assigneeId: 'me', due: 'week', q: 'a b' }),
    );
    const params = new URLSearchParams(query.slice(1));
    expect(params.getAll('status_id')).toEqual(['10', '20']);
    expect(params.getAll('tag_id')).toEqual(['5', '6']);
    expect(params.get('assignee_id')).toBe('me');
    expect(params.get('due')).toBe('week');
    expect(params.get('q')).toBe('a b');
  });
});

describe('URL search-param encoding (Task 47)', () => {
  it('absent params derive to EMPTY_FILTERS', () => {
    expect(filtersFromSearchParams(new URLSearchParams())).toEqual(EMPTY_FILTERS);
    expect(filtersFromSearchParams(new URLSearchParams('task=11&view=list'))).toEqual(
      EMPTY_FILTERS,
    );
  });

  it('parses every filter param (repeatable id lists, me assignee)', () => {
    const parsed = filtersFromSearchParams(
      new URLSearchParams(
        'status_id=10&status_id=20&status_category=in_progress&assignee_id=me&tag_id=5&tag_id=6&due=week&q=login',
      ),
    );
    expect(parsed).toEqual({
      ...EMPTY_FILTERS,
      statusIds: [10, 20],
      statusCategory: 'in_progress',
      assigneeId: 'me',
      tagIds: [5, 6],
      due: 'week',
      q: 'login',
      customFieldFilters: [],
      customFieldEmpty: [],
      customSort: null,
    });
    expect(filtersFromSearchParams(new URLSearchParams('assignee_id=42')).assigneeId).toBe(42);
  });

  it('malformed values fall back per-param, keeping the valid subset', () => {
    const parsed = filtersFromSearchParams(
      new URLSearchParams(
        'status_id=oops&status_id=20&status_id=-3&status_id=2.5&status_id=20&status_category=bogus&assignee_id=abc&tag_id=nope&tag_id=7&due=someday',
      ),
    );
    expect(parsed).toEqual({
      ...EMPTY_FILTERS,
      statusIds: [20],
      tagIds: [7],
    });
    expect(filtersFromSearchParams(new URLSearchParams('assignee_id=0')).assigneeId).toBeNull();
    expect(filtersFromSearchParams(new URLSearchParams('assignee_id=1.5')).assigneeId).toBeNull();
    expect(
      filtersFromSearchParams(new URLSearchParams('status_category=done&due=none')),
    ).toMatchObject({ statusCategory: 'done', due: 'none' });
  });

  it('applying writes canonical params, preserves unrelated ones, and round-trips', () => {
    const base = new URLSearchParams('task=11&view=list&unrelated=keep&status_id=999');
    const value = filters({
      statusIds: [10, 20],
      statusCategory: 'todo',
      assigneeId: 'me',
      tagIds: [5],
      due: 'overdue',
      q: 'login',
    });
    const applied = applyFiltersToSearchParams(base, value);
    expect(applied.get('task')).toBe('11');
    expect(applied.get('view')).toBe('list');
    expect(applied.get('unrelated')).toBe('keep');
    expect(applied.getAll('status_id')).toEqual(['10', '20']);
    expect(filtersFromSearchParams(applied)).toEqual(value);
    // The input params object is not mutated.
    expect(base.getAll('status_id')).toEqual(['999']);

    const cleared = applyFiltersToSearchParams(applied, EMPTY_FILTERS);
    expect(cleared.toString()).toBe('task=11&view=list&unrelated=keep');
    expect(filtersFromSearchParams(cleared)).toEqual(EMPTY_FILTERS);
  });

  it('URL-derived filters replay byte-identically through buildTaskFilterQuery', () => {
    const fromUrl = filtersFromSearchParams(
      new URLSearchParams(
        'status_id=10&status_id=20&status_category=done&assignee_id=42&tag_id=5&tag_id=6&due=today&q=a+b',
      ),
    );
    const fromState = filters({
      statusIds: [10, 20],
      statusCategory: 'done',
      assigneeId: 42,
      tagIds: [5, 6],
      due: 'today',
      q: 'a b',
    });
    expect(buildTaskFilterQuery(fromUrl)).toBe(buildTaskFilterQuery(fromState));
    expect(buildTaskFilterQuery(fromUrl)).toBe(
      '&status_id=10&status_id=20&status_category=done&assignee_id=42&tag_id=5&tag_id=6&due=today&q=a+b',
    );
    // Saved criteria -> params -> filters is the same identity.
    const savedCriteria = criteriaFromFilters(fromState);
    const viaParams = filtersFromSearchParams(
      applyFiltersToSearchParams(new URLSearchParams(), filtersFromCriteria(savedCriteria)),
    );
    expect(buildTaskFilterQuery(viaParams)).toBe(buildTaskFilterQuery(fromState));
  });
});

describe('milestone filter', () => {
  it('round-trips through criteria, URL params and the server replay', () => {
    const value = filters({ milestone: true });
    expect(criteriaFromFilters(value)).toEqual({ is_milestone: true });
    expect(filtersFromCriteria({ is_milestone: true })).toEqual(value);
    expect(filtersFromSearchParams(new URLSearchParams('is_milestone=true'))).toEqual(value);
    expect(filtersFromSearchParams(new URLSearchParams('is_milestone=nope')).milestone).toBeNull();
    expect(buildTaskFilterQuery(value)).toBe('&is_milestone=true');
    expect(isEmptyFilters(value)).toBe(false);
  });

  it('matches tasks client-side for both boolean values', () => {
    const milestone = makeTask({ is_milestone: true });
    expect(taskMatchesFilters(milestone, filters({ milestone: true }), null)).toBe(true);
    expect(taskMatchesFilters(makeTask(), filters({ milestone: true }), null)).toBe(false);
    expect(taskMatchesFilters(makeTask(), filters({ milestone: false }), null)).toBe(true);
    expect(taskMatchesFilters(milestone, filters({ milestone: false }), null)).toBe(false);
  });
});

describe('canonical filter codec', () => {
  it('exposes exactly the cross-language param names', () => {
    expect(FILTER_PARAM_NAMES).toEqual([
      'status_id',
      'status_category',
      'assignee_id',
      'tag_id',
      'due',
      'q',
      'priority',
      'due_before',
      'due_after',
      'start_before',
      'start_after',
      'created_by',
      'watcher',
      'approval_state',
      'approver_id',
      'completed',
      'is_milestone',
      'custom_field_id',
      'custom_field_value',
      'custom_field_empty',
      'custom_sort',
    ]);
  });

  it('URL, criteria and replay encodings agree for a full filter state', () => {
    const value = filters({
      statusIds: [10, 20],
      statusCategory: 'in_progress',
      assigneeId: 42,
      tagIds: [5, 6],
      due: 'week',
      q: ' login ',
    });
    const viaUrl = filtersFromSearchParams(
      applyFiltersToSearchParams(new URLSearchParams('view=list'), value),
    );
    expect(viaUrl).toEqual(value);
    const viaCriteria = filtersFromCriteria(criteriaFromFilters(value));
    expect(viaCriteria).toEqual({ ...value, q: value.q.trim() });
    const viaReplay = filtersFromSearchParams(
      new URLSearchParams(buildTaskFilterQuery(value).slice(1)),
    );
    expect(viaReplay).toEqual({ ...value, q: value.q.trim() });
  });
});

describe('taskMatchesFilters', () => {
  const today = '2026-01-15';

  it('matches status, category, assignee (incl. me), tags, due, and text', () => {
    const task = makeTask({ tag_ids: [5], due_date: '2026-01-10' });
    expect(taskMatchesFilters(task, filters(), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ statusIds: [10] }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ statusIds: [20] }), 42, today)).toBe(false);
    expect(taskMatchesFilters(task, filters({ statusCategory: 'todo' }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ statusCategory: 'done' }), 42, today)).toBe(false);
    expect(taskMatchesFilters(task, filters({ assigneeId: 'me' }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ assigneeId: 'me' }), 7, today)).toBe(false);
    expect(taskMatchesFilters(task, filters({ assigneeId: 42 }), 7, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ tagIds: [9, 5] }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ tagIds: [9] }), 42, today)).toBe(false);
    expect(taskMatchesFilters(task, filters({ due: 'overdue' }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ due: 'today' }), 42, today)).toBe(false);
    expect(taskMatchesFilters(task, filters({ due: 'none' }), 42, today)).toBe(false);
    expect(taskMatchesFilters(task, filters({ q: 'AUTH' }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ q: 'dsp-1' }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ q: 'absent' }), 42, today)).toBe(false);
  });

  it('assignee criterion matches co-assignees, not only the primary', () => {
    const task = makeTask({
      assignee_id: 42,
      assignees: [
        { user: { id: 42, username: 'user42', display_name: 'User 42' }, is_primary: true },
        { user: { id: 7, username: 'seven', display_name: 'Seven' }, is_primary: false },
      ],
    });
    expect(taskMatchesFilters(task, filters({ assigneeId: 7 }), null, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ assigneeId: 'me' }), 7, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ assigneeId: 8 }), null, today)).toBe(false);
  });

  it('week window is today through today+7 inclusive', () => {
    const edge = makeTask({ due_date: '2026-01-22' });
    const beyond = makeTask({ due_date: '2026-01-23' });
    expect(taskMatchesFilters(edge, filters({ due: 'week' }), 42, today)).toBe(true);
    expect(taskMatchesFilters(beyond, filters({ due: 'week' }), 42, today)).toBe(false);
  });
});

describe('filtersFromCriteria hardening (fix round 1)', () => {
  it('malformed server criteria degrade to empty filters, never crash', () => {
    const malformed = {
      status_ids: 'not-an-array',
      tag_ids: [5, 'x', null, Number.NaN],
      assignee_id: { id: 1 },
      status_category: 'doing',
      due: 'someday',
      q: 42,
    } as unknown as Parameters<typeof filtersFromCriteria>[0];
    expect(filtersFromCriteria(malformed)).toEqual({
      ...EMPTY_FILTERS,
      tagIds: [5],
    });
    expect(
      filtersFromCriteria(null as unknown as Parameters<typeof filtersFromCriteria>[0]),
    ).toEqual(EMPTY_FILTERS);
    expect(
      filtersFromCriteria({ status_ids: [10, 'bad', 20] } as unknown as Parameters<
        typeof filtersFromCriteria
      >[0]).statusIds,
    ).toEqual([10, 20]);
  });
});

describe('vocabulary round-trip', () => {
  it.each([...STATUS_CATEGORIES])(
    'category %s survives URL and criteria round-trips',
    (category) => {
      const fromUrl = filtersFromSearchParams(new URLSearchParams({ status_category: category }));
      expect(fromUrl.statusCategory).toBe(category);
      expect(filtersFromCriteria(criteriaFromFilters(fromUrl)).statusCategory).toBe(category);
    },
  );

  it.each([...DUE_VALUES])('due %s survives URL and criteria round-trips', (due) => {
    const fromUrl = filtersFromSearchParams(new URLSearchParams({ due }));
    expect(fromUrl.due).toBe(due);
    expect(filtersFromCriteria(criteriaFromFilters(fromUrl)).due).toBe(due);
  });
});

describe('EAB-87 list-parity filters', () => {
  const today = '2026-01-15';

  it('round-trips priority, date bounds, creator, watcher and completion', () => {
    const value = filters({
      priority: ['high', 'urgent'],
      dueBefore: '2026-02-01',
      dueAfter: '2026-01-01',
      startBefore: '2026-02-15',
      startAfter: '2026-01-15',
      createdById: 7,
      watcherId: 'me',
      completed: false,
    });
    const viaUrl = filtersFromSearchParams(
      applyFiltersToSearchParams(new URLSearchParams('view=list'), value),
    );
    expect(viaUrl).toEqual(value);
    expect(filtersFromCriteria(criteriaFromFilters(value))).toEqual(value);
    const replay = buildTaskFilterQuery(value);
    expect(replay).toContain('&priority=high&priority=urgent');
    expect(replay).toContain('&due_before=2026-02-01&due_after=2026-01-01');
    expect(replay).toContain('&created_by=7&watcher=me&completed=false');
  });

  it('drops malformed values per param', () => {
    const parsed = filtersFromSearchParams(
      new URLSearchParams(
        'priority=high&priority=bogus&due_before=2026-13-40&due_after=2026-01-02&created_by=abc&watcher=me&completed=maybe',
      ),
    );
    expect(parsed.priority).toEqual(['high']);
    expect(parsed.dueBefore).toBe('');
    expect(parsed.dueAfter).toBe('2026-01-02');
    expect(parsed.createdById).toBeNull();
    expect(parsed.watcherId).toBe('me');
    expect(parsed.completed).toBeNull();
  });

  it('matches the new fields client-side (inclusive bounds, unset dates excluded)', () => {
    const task = makeTask({
      priority: 'high',
      due_date: '2026-01-10',
      start_date: '2026-01-05',
      creator_id: 7,
      watching: true,
      completed_at: '2026-01-11T00:00:00Z',
    });
    expect(taskMatchesFilters(task, filters({ priority: ['high'] }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ priority: ['low'] }), 42, today)).toBe(false);
    expect(taskMatchesFilters(task, filters({ dueAfter: '2026-01-10' }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ dueAfter: '2026-01-11' }), 42, today)).toBe(false);
    expect(taskMatchesFilters(task, filters({ dueBefore: '2026-01-10' }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ startBefore: '2026-01-04' }), 42, today)).toBe(false);
    expect(taskMatchesFilters(task, filters({ createdById: 7 }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ createdById: 8 }), 42, today)).toBe(false);
    expect(taskMatchesFilters(task, filters({ watcherId: 'me' }), 42, today)).toBe(true);
    // A numeric watcher is exact when it is the caller, and otherwise left to
    // the server-side list view instead of hiding board tasks.
    expect(taskMatchesFilters(task, filters({ watcherId: 42 }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ watcherId: 7 }), 42, today)).toBe(true);
    expect(
      taskMatchesFilters(makeTask({ watching: false }), filters({ watcherId: 42 }), 42, today),
    ).toBe(false);
    expect(taskMatchesFilters(task, filters({ completed: true }), 42, today)).toBe(true);
    expect(taskMatchesFilters(task, filters({ completed: false }), 42, today)).toBe(false);
    const undated = makeTask({ due_date: null });
    expect(taskMatchesFilters(undated, filters({ dueBefore: '2026-01-10' }), 42, today)).toBe(
      false,
    );
  });
});

describe('server sort codec', () => {
  it('parses field:direction with defaults and drops invalid input', () => {
    expect(parseTaskSort(null)).toBeNull();
    expect(parseTaskSort('priority')).toEqual({ field: 'priority', direction: 'asc' });
    expect(parseTaskSort('due_date:desc')).toEqual({ field: 'due_date', direction: 'desc' });
    expect(parseTaskSort('bogus:asc')).toBeNull();
    expect(parseTaskSort('priority:sideways')).toBeNull();
    expect(taskSortParam({ field: 'title', direction: 'desc' })).toBe('title:desc');
    expect(buildTaskSortQuery(null)).toBe('');
    expect(buildTaskSortQuery({ field: 'priority', direction: 'asc' })).toBe('&sort=priority:asc');
    expect(defaultSortDirection('created_at')).toBe('desc');
    expect(defaultSortDirection('priority')).toBe('asc');
  });
});

describe('filterBoardColumns', () => {
  it('filters tasks per column and recomputes counts', () => {
    const columns: BoardColumn[] = [
      {
        status: TODO,
        wip_limit: null,
        task_count: 2,
        tasks: [makeTask({ id: 1 }), makeTask({ id: 2, title: 'Other' })],
      },
      {
        status: DOING,
        wip_limit: 1,
        task_count: 1,
        tasks: [makeTask({ id: 3, status: DOING, title: 'Login page' })],
      },
    ];
    const filtered = filterBoardColumns(columns, filters({ q: 'login' }), 42, '2026-01-15');
    expect(filtered[0]?.tasks.map((task) => task.id)).toEqual([1]);
    expect(filtered[0]?.task_count).toBe(1);
    expect(filtered[1]?.tasks.map((task) => task.id)).toEqual([3]);
  });
});

describe('custom-field filter codec', () => {
  const withCustom = filters({
    customFieldFilters: [
      { fieldId: 5, value: 'opt-a' },
      { fieldId: 7, value: '42' },
    ],
    customFieldEmpty: [9],
    customSort: '5:desc',
  });

  it('round-trips pairs, empty ids and the sort through URL, criteria and replay', () => {
    const params = applyFiltersToSearchParams(new URLSearchParams('view=list&task=3'), withCustom);
    expect(params.get('view')).toBe('list');
    expect(params.get('task')).toBe('3');
    expect(params.getAll('custom_field_id')).toEqual(['5', '7']);
    expect(params.getAll('custom_field_value')).toEqual(['opt-a', '42']);
    expect(params.getAll('custom_field_empty')).toEqual(['9']);
    expect(params.get('custom_sort')).toBe('5:desc');
    expect(filtersFromSearchParams(params)).toEqual(withCustom);
    expect(filtersFromCriteria(criteriaFromFilters(withCustom))).toEqual(withCustom);
    const replay = new URLSearchParams(buildTaskFilterQuery(withCustom).slice(1));
    expect(replay.getAll('custom_field_id')).toEqual(['5', '7']);
    expect(replay.getAll('custom_field_value')).toEqual(['opt-a', '42']);
    expect(filtersFromSearchParams(replay)).toEqual(withCustom);
  });

  it('drops malformed pairs, duplicate pairs and invalid sorts', () => {
    const parsed = filtersFromSearchParams(
      new URLSearchParams(
        'custom_field_id=oops&custom_field_value=x&custom_field_id=5&custom_field_value=a&custom_field_id=5&custom_field_value=a&custom_field_id=6&custom_field_value=b&custom_field_id=-1&custom_field_value=c&custom_field_empty=0&custom_field_empty=9&custom_field_empty=9&custom_sort=5:sideways',
      ),
    );
    expect(parsed.customFieldFilters).toEqual([
      { fieldId: 5, value: 'a' },
      { fieldId: 6, value: 'b' },
    ]);
    expect(parsed.customFieldEmpty).toEqual([9]);
    expect(parsed.customSort).toBeNull();
  });

  it('clearing writes no custom params and criteria stay omitted', () => {
    const applied = applyFiltersToSearchParams(
      new URLSearchParams('custom_field_id=5&custom_field_value=a&custom_sort=5:asc'),
      EMPTY_FILTERS,
    );
    expect(applied.toString()).toBe('');
    expect(criteriaFromFilters(EMPTY_FILTERS)).toEqual({});
  });
});

describe('custom-field client matching', () => {
  const today = '2026-01-15';
  const fields = [
    customField({
      id: 5,
      field_type: 'single_select',
      options: [
        { id: 'prod', label: 'Production', color: null },
        { id: 'dev', label: 'Dev', color: null },
      ],
    }),
    customField({ id: 7, field_type: 'number' }),
    customField({
      id: 8,
      field_type: 'multi_select',
      options: [
        { id: 'a', label: 'A', color: null },
        { id: 'b', label: 'B', color: null },
      ],
    }),
  ];
  const task = makeTask({
    custom_field_values: [
      { field_id: 5, value: 'prod' },
      { field_id: 7, value: 12 },
      { field_id: 8, value: ['a', 'b'] },
    ],
  });

  it('matches option ids, numbers and multi values', () => {
    expect(
      taskMatchesFilters(
        task,
        filters({ customFieldFilters: [{ fieldId: 5, value: 'prod' }] }),
        42,
        today,
        fields,
      ),
    ).toBe(true);
    expect(
      taskMatchesFilters(
        task,
        filters({ customFieldFilters: [{ fieldId: 5, value: 'dev' }] }),
        42,
        today,
        fields,
      ),
    ).toBe(false);
    expect(
      taskMatchesFilters(
        task,
        filters({ customFieldFilters: [{ fieldId: 7, value: '12' }] }),
        42,
        today,
        fields,
      ),
    ).toBe(true);
    expect(
      taskMatchesFilters(
        task,
        filters({ customFieldFilters: [{ fieldId: 8, value: 'b' }] }),
        42,
        today,
        fields,
      ),
    ).toBe(true);
  });

  it('empty filters match unset values only', () => {
    expect(taskMatchesFilters(task, filters({ customFieldEmpty: [8] }), 42, today)).toBe(false);
    expect(taskMatchesFilters(makeTask(), filters({ customFieldEmpty: [8] }), 42, today)).toBe(
      true,
    );
  });
});

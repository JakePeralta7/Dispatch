import { describe, expect, it } from 'vitest';
import type {
  CustomFieldRead,
  ProjectCustomFieldRead,
  StatusSummary,
  TaskRead,
} from '../api/hooks';
import {
  customFieldSortValue,
  customFieldValueMatches,
  formatCustomFieldValue,
  groupTasksByCustomField,
  isEmptyCustomFieldValue,
  isUnsetCustomFieldValue,
  taskCustomFieldValue,
} from './custom-fields';

const TODO: StatusSummary = {
  id: 10,
  name: 'Todo',
  color: null,
  position_key: 'a',
  category: 'todo',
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
    board_id: 7,
    parent_task_id: null,
    approval_state: 'not_required',
    approval_pending: false,
    approval_approver_ids: [],
    my_approval_decision: null,
    title: 'Task',
    description_json: null,
    description_text: '',
    priority: 'none',
    status: TODO,
    status_id: TODO.id,
    assignee: null,
    assignee_id: null,
    assignees: [],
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

function makeField(overrides: Partial<CustomFieldRead> = {}): CustomFieldRead {
  return {
    id: 5,
    workspace_id: 1,
    name: 'Environment',
    field_type: 'single_select',
    description: null,
    options: [
      { id: 'prod', label: 'Production', color: null },
      { id: 'dev', label: 'Dev', color: null },
    ],
    is_archived: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

function makeProjectField(field: CustomFieldRead): ProjectCustomFieldRead {
  return {
    project_id: 1,
    field,
    is_required: false,
    default_value: null,
    position_key: 'a',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  };
}

describe('custom field values', () => {
  it('reads a task value by field id and tolerates absent values', () => {
    const task = makeTask({
      custom_field_values: [
        { field_id: 5, value: 'prod' },
        { field_id: 7, value: 12 },
      ],
    });
    expect(taskCustomFieldValue(task, 5)).toBe('prod');
    expect(taskCustomFieldValue(task, 7)).toBe(12);
    expect(taskCustomFieldValue(task, 9)).toBeUndefined();
    expect(taskCustomFieldValue(makeTask(), 5)).toBeUndefined();
  });

  it('distinguishes unset from stored falsy values', () => {
    expect(isUnsetCustomFieldValue(null)).toBe(true);
    expect(isUnsetCustomFieldValue('')).toBe(true);
    expect(isUnsetCustomFieldValue([])).toBe(true);
    expect(isUnsetCustomFieldValue(false)).toBe(false);
    expect(isUnsetCustomFieldValue(0)).toBe(false);
    // A checkbox only needs a stored value: false satisfies required.
    expect(isEmptyCustomFieldValue('checkbox', false)).toBe(false);
    expect(isEmptyCustomFieldValue('checkbox', true)).toBe(false);
    expect(isEmptyCustomFieldValue('checkbox', null)).toBe(true);
    expect(isEmptyCustomFieldValue('checkbox', undefined)).toBe(true);
    expect(isEmptyCustomFieldValue('multi_select', [])).toBe(true);
    expect(isEmptyCustomFieldValue('multi_select', ['a'])).toBe(false);
  });

  it('formats option labels, multi values, checkboxes and dates', () => {
    const field = makeField();
    expect(formatCustomFieldValue(field, 'prod')).toBe('Production');
    expect(formatCustomFieldValue(field, 'unknown')).toBe('unknown');
    expect(formatCustomFieldValue(makeField({ field_type: 'checkbox' }), true)).toBe('Yes');
    expect(formatCustomFieldValue(makeField({ field_type: 'checkbox' }), false)).toBe('No');
    expect(formatCustomFieldValue(makeField({ field_type: 'multi_select' }), ['prod', 'dev'])).toBe(
      'Production, Dev',
    );
    expect(formatCustomFieldValue(makeField({ field_type: 'date' }), '2026-02-01')).toBe(
      '2026-02-01',
    );
    expect(formatCustomFieldValue(makeField({ field_type: 'text' }), '')).toBe('\u2014');
  });

  it('sorts numbers numerically and selects by option order', () => {
    expect(customFieldSortValue(makeField({ field_type: 'number' }), 20)).toBe(20);
    expect(customFieldSortValue(makeField({ field_type: 'number' }), 3)).toBe(3);
    expect(customFieldSortValue(makeField(), 'dev')).toBe(1);
    expect(customFieldSortValue(makeField(), 'prod')).toBe(0);
    expect(customFieldSortValue(makeField(), 'missing')).toBe(2);
  });

  it('matches per type, mirroring the server filter semantics', () => {
    expect(customFieldValueMatches(makeField(), 'prod', 'prod')).toBe(true);
    expect(customFieldValueMatches(makeField(), 'prod', 'Production')).toBe(true);
    expect(customFieldValueMatches(makeField(), 'prod', 'dev')).toBe(false);
    // Text is exact unless the filter starts with ~ (case-insensitive contains).
    expect(customFieldValueMatches(makeField({ field_type: 'text' }), 'Bug fix', 'bug')).toBe(
      false,
    );
    expect(customFieldValueMatches(makeField({ field_type: 'text' }), 'Bug fix', '~bug')).toBe(
      true,
    );
    expect(customFieldValueMatches(makeField({ field_type: 'text' }), 'Bug fix', 'Bug fix')).toBe(
      true,
    );
    // Dates compare as exact ISO strings, not substrings.
    expect(
      customFieldValueMatches(makeField({ field_type: 'date' }), '2026-02-01', '2026-02-01'),
    ).toBe(true);
    expect(
      customFieldValueMatches(makeField({ field_type: 'date' }), '2026-02-01', '2026-02'),
    ).toBe(false);
    // Numbers compare numerically ('1' must not match 10).
    expect(customFieldValueMatches(makeField({ field_type: 'number' }), 12, '12')).toBe(true);
    expect(customFieldValueMatches(makeField({ field_type: 'number' }), 10, '1')).toBe(false);
    expect(customFieldValueMatches(makeField({ field_type: 'checkbox' }), true, 'true')).toBe(true);
    expect(customFieldValueMatches(makeField({ field_type: 'checkbox' }), false, 'true')).toBe(
      false,
    );
    // Multi-select is containment, not substring.
    expect(
      customFieldValueMatches(makeField({ field_type: 'multi_select' }), ['prod', 'dev'], 'dev'),
    ).toBe(true);
    expect(
      customFieldValueMatches(makeField({ field_type: 'multi_select' }), ['prod'], 'dev'),
    ).toBe(false);
    expect(customFieldValueMatches(undefined, ['a', 'b'], 'b')).toBe(true);
    expect(customFieldValueMatches(undefined, 'Hello', 'ell')).toBe(false);
    expect(customFieldValueMatches(makeField(), 'prod', '')).toBe(true);
  });
});

describe('groupTasksByCustomField', () => {
  it('groups by option order and puts the unset group last', () => {
    const field = makeField();
    const tasks = [
      makeTask({ id: 1, custom_field_values: [{ field_id: 5, value: 'dev' }] }),
      makeTask({ id: 2, custom_field_values: [{ field_id: 5, value: 'prod' }] }),
      makeTask({ id: 3 }),
      makeTask({ id: 4, custom_field_values: [{ field_id: 5, value: 'dev' }] }),
    ];
    const groups = groupTasksByCustomField(tasks, makeProjectField(field));
    expect(groups.map((group) => group.label)).toEqual(['Production', 'Dev', 'No value']);
    expect(groups.map((group) => group.tasks.map((task) => task.id))).toEqual([[2], [1, 4], [3]]);
  });

  it('groups multi-select values by their combined option set', () => {
    const field = makeField({ field_type: 'multi_select' });
    const tasks = [
      makeTask({ id: 1, custom_field_values: [{ field_id: 5, value: ['prod', 'dev'] }] }),
      makeTask({ id: 2, custom_field_values: [{ field_id: 5, value: ['dev'] }] }),
    ];
    const groups = groupTasksByCustomField(tasks, makeProjectField(field));
    expect(groups.map((group) => group.label)).toEqual(['Production, Dev', 'Dev']);
  });
});

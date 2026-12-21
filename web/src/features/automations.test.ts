import { describe, expect, it } from 'vitest';
import {
  actionSummary,
  conditionSummary,
  defaultAction,
  draftFromRule,
  emptyDraft,
  normalizeCondition,
  parseIdList,
  runStatusTone,
  scorePercent,
  validateDraft,
} from './automations';

describe('automation draft validation', () => {
  it('accepts the empty draft shape', () => {
    const draft = emptyDraft();
    draft.name = 'Escalate urgent';
    draft.actions = [defaultAction('set_priority')];
    expect(validateDraft(draft)).toEqual([]);
  });

  it('requires a name and at least one action', () => {
    const draft = emptyDraft();
    draft.name = '   ';
    draft.actions = [];
    expect(validateDraft(draft)).toEqual(['Name the rule.', 'Add at least one action.']);
  });

  it('requires an interval for scheduled rules', () => {
    const draft = emptyDraft();
    draft.name = 'Nightly';
    draft.trigger = 'scheduled';
    draft.intervalMinutes = '5';
    expect(validateDraft(draft).some((error) => error.includes('15 and 10080'))).toBe(true);
  });

  it('checks action-specific fields', () => {
    const draft = emptyDraft();
    draft.name = 'Assign someone';
    draft.actions = [{ type: 'assign', user_id: 0 }];
    expect(validateDraft(draft)).toContain('Action 1 (assign): choose a user.');
  });

  it('requires a custom-field name on conditions', () => {
    const draft = emptyDraft();
    draft.name = 'Risk';
    draft.conditions = [{ field: 'custom_field', op: 'eq', value: 'high' }];
    expect(validateDraft(draft)).toContain('Condition 1: name the custom field.');
  });
});

describe('automation summaries', () => {
  it('renders condition and action summaries', () => {
    expect(conditionSummary({ field: 'priority', op: 'eq', value: 'high' })).toBe(
      'Priority is high',
    );
    expect(actionSummary({ type: 'set_status', status_id: 4 })).toBe('Set status #4');
    expect(actionSummary({ type: 'create_task', title: 'Follow up', subtask: true })).toBe(
      'Create subtask: Follow up',
    );
  });

  it('maps run statuses to badge tones', () => {
    expect(runStatusTone('succeeded')).toBe('success');
    expect(runStatusTone('failed')).toBe('danger');
    expect(runStatusTone('pending')).toBe('warning');
    expect(runStatusTone('skipped')).toBe('neutral');
  });

  it('normalizes list and day-window condition values to typed JSON', () => {
    expect(normalizeCondition({ field: 'tags', op: 'contains', value: '1, 2' }).value).toEqual([
      1, 2,
    ]);
    expect(normalizeCondition({ field: 'due_date', op: 'within_days', value: '3' }).value).toBe(3);
    const roundTrip = normalizeCondition(
      normalizeCondition({ field: 'status', op: 'in', value: [1, 2] }),
    );
    expect(roundTrip.value).toEqual([1, 2]);
  });

  it('formats scores and id lists', () => {
    expect(scorePercent(0.5)).toBe('50%');
    expect(scorePercent(1.7)).toBe('100%');
    expect(parseIdList('3, 4 x 5')).toEqual([3, 4, 5]);
  });

  it('round-trips a rule into a draft', () => {
    const draft = draftFromRule({
      id: 1,
      workspace_id: 1,
      project_id: 2,
      name: 'Rule',
      description: null,
      trigger: 'task.created',
      trigger_config: {},
      conditions: { match: 'any', items: [{ field: 'priority', op: 'eq', value: 'high' }] },
      actions: [{ type: 'set_priority', priority: 'high' }],
      is_enabled: true,
      run_as_user_id: null,
      created_by_id: 1,
      updated_by_id: 1,
      version: 3,
      position: 1,
      last_triggered_at: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    } as never);
    expect(draft.match).toBe('any');
    expect(draft.conditions).toHaveLength(1);
    expect(draft.runAsUserId).toBe('');
  });
});

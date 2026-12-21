/**
 * Automation rule draft helpers (EAB-91): pure label, default and validation
 * logic shared by the builder dialog, the rules list and their tests.
 */
import type { AutomationAction, AutomationCondition, AutomationRuleRead } from '../api/types';

export type AutomationTrigger = AutomationRuleRead['trigger'];
export type AutomationActionType = AutomationAction['type'];

export interface RuleDraft {
  name: string;
  description: string;
  trigger: AutomationTrigger;
  intervalMinutes: string;
  dueWithinDays: string;
  match: 'all' | 'any';
  conditions: AutomationCondition[];
  actions: AutomationAction[];
  isEnabled: boolean;
  runAsUserId: string;
}

export const TRIGGER_OPTIONS: {
  value: AutomationTrigger;
  label: string;
  hint: string;
}[] = [
  { value: 'task.created', label: 'Task created', hint: 'A task is created in the project.' },
  {
    value: 'task.updated',
    label: 'Task updated',
    hint: 'A field, tag, assignee or watcher changes.',
  },
  {
    value: 'task.status_changed',
    label: 'Status changed',
    hint: 'A task moves to another status.',
  },
  {
    value: 'task.due_soon',
    label: 'Due soon',
    hint: 'The scheduler sees a due date inside the window.',
  },
  { value: 'task.overdue', label: 'Overdue', hint: 'The scheduler sees a past due date.' },
  { value: 'comment.added', label: 'Comment added', hint: 'Someone comments on a task.' },
  {
    value: 'form.submitted',
    label: 'Form submitted (reserved)',
    hint: 'Accepted now; fires when the forms feature emits the event.',
  },
  {
    value: 'scheduled',
    label: 'Scheduled',
    hint: 'Fires on an interval even without a task event.',
  },
];

export const CONDITION_FIELD_OPTIONS: {
  value: AutomationCondition['field'];
  label: string;
}[] = [
  { value: 'status', label: 'Status' },
  { value: 'category', label: 'Status category' },
  { value: 'assignee', label: 'Assignee' },
  { value: 'co_assignee', label: 'Co-assignee' },
  { value: 'priority', label: 'Priority' },
  { value: 'tags', label: 'Tags' },
  { value: 'custom_field', label: 'Custom field' },
  { value: 'due_date', label: 'Due date' },
  { value: 'start_date', label: 'Start date' },
  { value: 'title', label: 'Title' },
  { value: 'description', label: 'Description' },
];

export const OPERATOR_OPTIONS: {
  value: AutomationCondition['op'];
  label: string;
}[] = [
  { value: 'eq', label: 'is' },
  { value: 'ne', label: 'is not' },
  { value: 'in', label: 'is any of' },
  { value: 'not_in', label: 'is none of' },
  { value: 'contains', label: 'contains' },
  { value: 'not_contains', label: 'does not contain' },
  { value: 'is_empty', label: 'is empty' },
  { value: 'is_not_empty', label: 'is not empty' },
  { value: 'before', label: 'is before' },
  { value: 'after', label: 'is after' },
  { value: 'within_days', label: 'is within days' },
];

export const ACTION_OPTIONS: {
  value: AutomationActionType;
  label: string;
  needsTask: boolean;
}[] = [
  { value: 'assign', label: 'Assign (replace assignees)', needsTask: true },
  { value: 'add_assignee', label: 'Add assignee', needsTask: true },
  { value: 'set_status', label: 'Set status', needsTask: true },
  { value: 'set_priority', label: 'Set priority', needsTask: true },
  { value: 'set_due_date', label: 'Set due date', needsTask: true },
  { value: 'set_start_date', label: 'Set start date', needsTask: true },
  { value: 'add_tags', label: 'Add tags', needsTask: true },
  { value: 'remove_tags', label: 'Remove tags', needsTask: true },
  { value: 'add_watcher', label: 'Add watcher', needsTask: true },
  { value: 'add_comment', label: 'Add comment', needsTask: true },
  { value: 'notify', label: 'Notify users', needsTask: true },
  { value: 'create_task', label: 'Create task', needsTask: false },
  { value: 'call_webhook', label: 'Call webhook', needsTask: false },
  { value: 'set_board', label: 'Move to board', needsTask: true },
  { value: 'set_custom_field', label: 'Set custom field', needsTask: true },
];

export const PRIORITY_OPTIONS = ['none', 'low', 'medium', 'high', 'urgent'] as const;

export function emptyDraft(): RuleDraft {
  return {
    name: '',
    description: '',
    trigger: 'task.created',
    intervalMinutes: '60',
    dueWithinDays: '1',
    match: 'all',
    conditions: [],
    actions: [{ type: 'set_priority', priority: 'medium' }],
    isEnabled: true,
    runAsUserId: '',
  };
}

export function draftFromRule(rule: AutomationRuleRead): RuleDraft {
  const config = rule.trigger_config ?? {};
  return {
    name: rule.name,
    description: rule.description ?? '',
    trigger: rule.trigger,
    intervalMinutes: String(config.interval_minutes ?? 60),
    dueWithinDays: String(config.due_within_days ?? 1),
    match: (rule.conditions?.match as 'all' | 'any') ?? 'all',
    conditions: [...((rule.conditions?.items as AutomationCondition[] | undefined) ?? [])],
    actions: [...rule.actions],
    isEnabled: rule.is_enabled,
    runAsUserId: rule.run_as_user_id === null ? '' : String(rule.run_as_user_id),
  };
}

export function defaultCondition(): AutomationCondition {
  return { field: 'priority', op: 'eq', value: 'high' };
}

export function defaultAction(type: AutomationActionType): AutomationAction {
  switch (type) {
    case 'set_priority':
      return { type: 'set_priority', priority: 'medium' };
    case 'set_status':
      return { type: 'set_status', status_id: 0 };
    case 'assign':
    case 'add_assignee':
    case 'add_watcher':
      return { type, user_id: 0 };
    case 'set_due_date':
    case 'set_start_date':
      return { type, date_offset_days: 7 };
    case 'add_tags':
    case 'remove_tags':
      return { type, tag_ids: [] };
    case 'add_comment':
      return { type, comment_body: '' };
    case 'notify':
      return { type, user_ids: [] };
    case 'create_task':
      return { type, title: 'Follow up', subtask: false };
    case 'call_webhook':
      return { type, webhook_id: 0 };
    case 'set_board':
      return { type, board_id: 0 };
    case 'set_custom_field':
      return { type, key: '', value: '' };
    default:
      return { type };
  }
}

/** Parse a comma/space separated id list into positive integers. */
export function parseIdList(raw: string): number[] {
  return raw
    .split(/[,\s]+/)
    .map((part) => Number(part))
    .filter((value) => Number.isInteger(value) && value > 0);
}

export type ConditionValueKind = 'int' | 'int_list' | 'str_list' | 'date' | 'days' | 'text';

/**
 * The value type a condition's field/operator pair expects. The builder uses
 * it to render a typed editor, and normalisation uses it to serialise the
 * canonical JSON (numbers for ids and day windows, arrays for list operators,
 * ISO dates for date comparisons) instead of a lossy string.
 */
export function conditionValueKind(condition: AutomationCondition): ConditionValueKind {
  const { field, op } = condition;
  if (field === 'custom_field') return 'text';
  if (field === 'due_date' || field === 'start_date') {
    if (op === 'within_days') return 'days';
    if (op === 'is_empty' || op === 'is_not_empty') return 'text';
    return 'date';
  }
  if (op === 'is_empty' || op === 'is_not_empty') return 'text';
  if (field === 'tags') return 'int_list';
  if (field === 'status' || field === 'assignee' || field === 'co_assignee') {
    return op === 'in' || op === 'not_in' ? 'int_list' : 'int';
  }
  if (field === 'priority' || field === 'category') {
    return op === 'in' || op === 'not_in' ? 'str_list' : 'text';
  }
  return 'text';
}

/** Canonicalise one condition's value for its field/operator. */
export function normalizeCondition(condition: AutomationCondition): AutomationCondition {
  const kind = conditionValueKind(condition);
  const raw = condition.value;
  switch (kind) {
    case 'int_list': {
      const joined = Array.isArray(raw) ? raw.join(',') : String(raw ?? '');
      return { ...condition, value: parseIdList(joined) };
    }
    case 'int':
    case 'days': {
      const parsed = Number(raw);
      return { ...condition, value: Number.isFinite(parsed) ? parsed : undefined };
    }
    case 'str_list': {
      const values = Array.isArray(raw)
        ? raw.map(String)
        : String(raw ?? '')
            .split(',')
            .map((item) => item.trim())
            .filter(Boolean);
      return { ...condition, value: values };
    }
    case 'date':
      return { ...condition, value: raw == null || raw === '' ? undefined : String(raw) };
    default:
      return { ...condition, value: raw == null ? undefined : String(raw) };
  }
}

export function validateDraft(draft: RuleDraft): string[] {
  const errors: string[] = [];
  if (draft.name.trim() === '') errors.push('Name the rule.');
  if (draft.trigger === 'scheduled') {
    const interval = Number(draft.intervalMinutes);
    if (!Number.isInteger(interval) || interval < 15 || interval > 10080) {
      errors.push('Scheduled rules need an interval between 15 and 10080 minutes.');
    }
  }
  if (draft.actions.length === 0) errors.push('Add at least one action.');
  draft.actions.forEach((action, index) => {
    const label = 'Action ' + (index + 1) + ' (' + action.type + ')';
    switch (action.type) {
      case 'assign':
      case 'add_assignee':
      case 'add_watcher':
        if (!action.user_id) errors.push(label + ': choose a user.');
        break;
      case 'set_status':
        if (!action.status_id) errors.push(label + ': choose a status.');
        break;
      case 'set_priority':
        if (!action.priority) errors.push(label + ': choose a priority.');
        break;
      case 'set_due_date':
      case 'set_start_date':
        if (action.date == null && action.date_offset_days == null) {
          errors.push(label + ': set a date or a day offset.');
        }
        break;
      case 'add_tags':
      case 'remove_tags':
        if (!action.tag_ids || action.tag_ids.length === 0) {
          errors.push(label + ': choose at least one tag.');
        }
        break;
      case 'add_comment':
        if (!action.comment_body?.trim()) errors.push(label + ': write a comment.');
        break;
      case 'notify':
        if (!action.user_ids || action.user_ids.length === 0) {
          errors.push(label + ': choose recipients.');
        }
        break;
      case 'create_task':
        if (!action.title?.trim()) errors.push(label + ': write a title.');
        break;
      case 'call_webhook':
        if (!action.webhook_id) errors.push(label + ': choose a webhook.');
        break;
      case 'set_board':
        if (!action.board_id) errors.push(label + ': choose a board.');
        break;
      case 'set_custom_field':
        if (!action.key?.trim()) errors.push(label + ': name the field.');
        if (action.value == null || action.value === '') errors.push(label + ': set a value.');
        break;
      default:
        break;
    }
  });
  draft.conditions.forEach((condition, rawIndex) => {
    const indexLabel = 'Condition ' + (rawIndex + 1);
    const normalized = normalizeCondition(condition);
    if (condition.field === 'custom_field' && !condition.key?.trim()) {
      errors.push(indexLabel + ': name the custom field.');
    }
    if (condition.op === 'is_empty' || condition.op === 'is_not_empty') return;
    const value = normalized.value;
    if (
      value === undefined ||
      value === null ||
      value === '' ||
      (Array.isArray(value) && value.length === 0)
    ) {
      errors.push(indexLabel + ': set a comparison value.');
      return;
    }
    if (conditionValueKind(condition) === 'days' && Number(value) < 0) {
      errors.push(indexLabel + ': the day window cannot be negative.');
    }
  });
  return errors;
}

export function conditionSummary(condition: AutomationCondition): string {
  const field = CONDITION_FIELD_OPTIONS.find((item) => item.value === condition.field)?.label;
  const op = OPERATOR_OPTIONS.find((item) => item.value === condition.op)?.label;
  const key = condition.key ? condition.key + ' ' : '';
  const value =
    condition.value === undefined || condition.value === null
      ? ''
      : ' ' +
        (Array.isArray(condition.value) ? condition.value.join(', ') : String(condition.value));
  return key + (field ?? condition.field) + ' ' + (op ?? condition.op) + value;
}

export function actionSummary(action: AutomationAction): string {
  switch (action.type) {
    case 'set_priority':
      return 'Set priority to ' + String(action.priority ?? '?');
    case 'set_status':
      return 'Set status #' + String(action.status_id ?? '?');
    case 'assign':
    case 'add_assignee':
    case 'add_watcher':
      return action.type.replaceAll('_', ' ') + ' user #' + String(action.user_id ?? '?');
    case 'set_due_date':
    case 'set_start_date':
      return (
        action.type.replaceAll('_', ' ') +
        ' ' +
        (action.date ?? 'in ' + String(action.date_offset_days ?? '?') + ' days')
      );
    case 'add_tags':
    case 'remove_tags':
      return action.type.replaceAll('_', ' ') + ' ' + String((action.tag_ids ?? []).join(', '));
    case 'add_comment':
      return 'Comment: ' + String(action.comment_body ?? '');
    case 'notify':
      return 'Notify ' + String((action.user_ids ?? []).join(', '));
    case 'create_task':
      return (action.subtask ? 'Create subtask: ' : 'Create task: ') + String(action.title ?? '');
    case 'call_webhook':
      return 'Call webhook #' + String(action.webhook_id ?? '?');
    case 'set_board':
      return 'Move to board #' + String(action.board_id ?? '?');
    case 'set_custom_field':
      return 'Set ' + String(action.key ?? '?') + ' = ' + String(action.value ?? '');
    default:
      return action.type;
  }
}

export function runStatusTone(
  status: string,
): 'success' | 'danger' | 'warning' | 'neutral' | 'info' {
  switch (status) {
    case 'succeeded':
      return 'success';
    case 'failed':
    case 'dead_letter':
      return 'danger';
    case 'pending':
    case 'running':
      return 'warning';
    case 'skipped':
      return 'neutral';
    default:
      return 'info';
  }
}

export function scorePercent(score: number): string {
  return Math.round(Math.max(0, Math.min(1, score)) * 100) + '%';
}

import type { StatusCategory, TaskPriority } from '../api/types';

export type DueFilter = 'overdue' | 'today' | 'week' | 'none';

export const STATUS_CATEGORIES = [
  'todo',
  'in_progress',
  'done',
] as const satisfies readonly StatusCategory[];
export const TASK_PRIORITIES = [
  'none',
  'low',
  'medium',
  'high',
  'urgent',
] as const satisfies readonly TaskPriority[];
export const DUE_VALUES = [
  'overdue',
  'today',
  'week',
  'none',
] as const satisfies readonly DueFilter[];

// Compile-time completeness ratchet: fails if the generated union gains a member
// that the runtime array does not list.
type AssertNever<T extends never> = T;
type Missing<T extends readonly unknown[], U> = Exclude<U, T[number]>;
// Exported so noUnusedLocals (tsconfig.base) keeps the ratchet aliases.
export type _CategoryComplete = AssertNever<Missing<typeof STATUS_CATEGORIES, StatusCategory>>;
export type _PriorityComplete = AssertNever<Missing<typeof TASK_PRIORITIES, TaskPriority>>;

export const STATUS_CATEGORY_LABELS: Record<StatusCategory, string> = {
  todo: 'To do',
  in_progress: 'In progress',
  done: 'Done',
};

export const TASK_PRIORITY_LABELS: Record<TaskPriority, string> = {
  none: 'None',
  low: 'Low',
  medium: 'Medium',
  high: 'High',
  urgent: 'Urgent',
};

export const DUE_LABELS: Record<DueFilter, string> = {
  overdue: 'Overdue',
  today: 'Due today',
  week: 'Due this week',
  none: 'No due date',
};

export function isStatusCategory(value: unknown): value is StatusCategory {
  return STATUS_CATEGORIES.some((item) => item === value);
}

export function isDueFilter(value: unknown): value is DueFilter {
  return DUE_VALUES.some((item) => item === value);
}

export function isTaskPriority(value: unknown): value is TaskPriority {
  return TASK_PRIORITIES.some((item) => item === value);
}

import type { TaskRead } from '../../api/hooks';
import { addDaysISO } from '../shared/dates';

/**
 * My Tasks grouping (pure). Buckets are computed against a caller-supplied
 * local today (YYYY-MM-DD) so tests are deterministic and the result does
 * not depend on the viewer's UTC offset at render time. Completed tasks
 * (done-category status or a completed_at stamp) are excluded: this list
 * is the "what needs me" queue, not an archive.
 */
export type MyTasksGroupId = 'overdue' | 'today' | 'week' | 'later' | 'nodate';

export interface MyTasksGroup {
  id: MyTasksGroupId;
  label: string;
  tasks: TaskRead[];
}

export const MY_TASKS_GROUP_ORDER: readonly MyTasksGroupId[] = [
  'overdue',
  'today',
  'week',
  'later',
  'nodate',
];

const LABELS: Record<MyTasksGroupId, string> = {
  overdue: 'Overdue',
  today: 'Today',
  week: 'This week',
  later: 'Later',
  nodate: 'No date',
};

function compareTasks(a: TaskRead, b: TaskRead): number {
  const dueA = a.due_date ?? '9999-12-31';
  const dueB = b.due_date ?? '9999-12-31';
  if (dueA !== dueB) return dueA < dueB ? -1 : 1;
  return a.task_number - b.task_number;
}

export function groupMyTasks(tasks: readonly TaskRead[], todayISO: string): MyTasksGroup[] {
  const buckets: Record<MyTasksGroupId, TaskRead[]> = {
    overdue: [],
    today: [],
    week: [],
    later: [],
    nodate: [],
  };
  const weekEnd = addDaysISO(todayISO, 7);
  for (const task of tasks) {
    if (task.status.category === 'done' || task.completed_at !== null) continue;
    const due = task.due_date;
    if (due === null) buckets.nodate.push(task);
    else if (due < todayISO) buckets.overdue.push(task);
    else if (due === todayISO) buckets.today.push(task);
    else if (due <= weekEnd) buckets.week.push(task);
    else buckets.later.push(task);
  }
  return MY_TASKS_GROUP_ORDER.map((id) => ({
    id,
    label: LABELS[id],
    tasks: [...buckets[id]].sort(compareTasks),
  }));
}

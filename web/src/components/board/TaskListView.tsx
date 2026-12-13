import { Badge, type Column, DataTable } from '@ui';
import type { TaskRead } from '../../api/hooks';
import { isOverdueDate } from '../../features/shared/dates';
import { AssigneeChip, DueDateLabel, PriorityBadge } from './taskBits';

/**
 * List view over the fetched top-level tasks (client sorting inside
 * DataTable). Row click selects the task (highlight only); the detail
 * slideover is a later task's deliverable.
 */
export interface TaskListViewProps {
  tasks: readonly TaskRead[];
  loading: boolean;
  error?: unknown;
  onRetry?: () => void;
  selectedTaskId: number | null;
  onSelectTask: (task: TaskRead) => void;
}

export function TaskListView({
  tasks,
  loading,
  error,
  onRetry,
  selectedTaskId,
  onSelectTask,
}: TaskListViewProps) {
  const columns: Column<TaskRead>[] = [
    {
      id: 'key',
      header: 'Key',
      sortable: true,
      sortValue: (task) => task.key,
      cell: (task) => <span className="font-medium text-fg">{task.key}</span>,
    },
    {
      id: 'title',
      header: 'Title',
      sortable: true,
      sortValue: (task) => task.title,
      cell: (task) => task.title,
    },
    {
      id: 'status',
      header: 'Status',
      sortable: true,
      sortValue: (task) => task.status.name,
      cell: (task) => <Badge variant="neutral">{task.status.name}</Badge>,
    },
    {
      id: 'priority',
      header: 'Priority',
      sortable: true,
      sortValue: (task) => task.priority,
      cell: (task) => <PriorityBadge priority={task.priority} />,
    },
    {
      id: 'assignee',
      header: 'Assignee',
      sortable: true,
      sortValue: (task) => task.assignee?.display_name ?? '',
      cell: (task) =>
        task.assignee ? (
          <span className="inline-flex items-center gap-2">
            <AssigneeChip task={task} />
            <span>{task.assignee.display_name}</span>
          </span>
        ) : (
          '—'
        ),
    },
    {
      id: 'due_date',
      header: 'Due',
      sortable: true,
      sortValue: (task) => task.due_date ?? '9999-12-31',
      cell: (task) => (
        <span className={isOverdueDate(task.due_date) ? 'text-danger-700' : undefined}>
          <DueDateLabel dueDate={task.due_date} />
        </span>
      ),
    },
  ];

  return (
    <DataTable
      columns={columns}
      data={[...tasks]}
      keyExtractor={(task) => task.id}
      onRowClick={onSelectTask}
      rowClassName={(task) => (task.id === selectedTaskId ? 'bg-accent-50' : undefined)}
      loading={loading}
      error={error}
      onRetry={onRetry}
      caption="Project tasks"
      emptyMessage="No tasks match"
    />
  );
}

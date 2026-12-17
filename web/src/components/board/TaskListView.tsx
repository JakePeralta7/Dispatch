import { Badge, Button, type Column, DataTable, EmptyState } from '@ui';
import type { TaskRead } from '../../api/hooks';
import { isOverdueDate } from '../../features/shared/dates';
import { AssigneeChip, DueDateLabel, PriorityBadge } from './taskBits';

/**
 * List view over the fetched top-level tasks (client sorting inside
 * DataTable). Row click opens the task detail slideover (Task 10) and
 * highlights the selected row.
 */
export interface TaskListViewProps {
  tasks: readonly TaskRead[];
  loading: boolean;
  error?: unknown;
  onRetry?: () => void;
  selectedTaskId: number | null;
  onSelectTask: (task: TaskRead) => void;
  filtersActive: boolean;
  onClearFilters: () => void;
  canCreate: boolean;
  onCreateTask: () => void;
}

export function TaskListView({
  tasks,
  loading,
  error,
  onRetry,
  selectedTaskId,
  onSelectTask,
  filtersActive,
  onClearFilters,
  canCreate,
  onCreateTask,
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

  if (!loading && error == null && tasks.length === 0) {
    return filtersActive ? (
      <EmptyState
        title="No tasks match these filters"
        description="Try changing or clearing the active filters to see more project tasks."
        action={
          <Button type="button" variant="secondary" onClick={onClearFilters}>
            Clear filters
          </Button>
        }
      />
    ) : (
      <EmptyState
        title="No tasks yet"
        description="Create the first task to get this project moving."
        action={
          canCreate ? (
            <Button type="button" onClick={onCreateTask}>
              Create task
            </Button>
          ) : undefined
        }
      />
    );
  }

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
      emptyMessage="No tasks yet"
      renderCard={(task) => (
        <button
          type="button"
          onClick={() => onSelectTask(task)}
          className={`flex w-full flex-col gap-1.5 px-4 py-3 text-start touch-target focus-ring hover:bg-bg-muted ${task.id === selectedTaskId ? 'bg-accent-50' : ''}`}
        >
          <span className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-fg">{task.key}</span>
            <Badge variant="neutral">{task.status.name}</Badge>
            <PriorityBadge priority={task.priority} />
          </span>
          <span className="text-fg">{task.title}</span>
          <span className="flex flex-wrap items-center gap-2 text-small text-fg-muted">
            {task.assignee ? (
              <>
                <AssigneeChip task={task} />
                <span>{task.assignee.display_name}</span>
              </>
            ) : (
              <span>Unassigned</span>
            )}
            <DueDateLabel dueDate={task.due_date} />
          </span>
        </button>
      )}
    />
  );
}

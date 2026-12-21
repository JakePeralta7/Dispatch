import { Badge, Button, type Column, DataTable, EmptyState, SelectField } from '@ui';
import type { ProjectCustomFieldRead, TaskRead } from '../../api/hooks';
import {
  customFieldSortValue,
  formatCustomFieldValue,
  groupTasksByCustomField,
  taskCustomFieldValue,
} from '../../features/custom-fields';
import { isOverdueDate } from '../../features/shared/dates';
import {
  AssigneeChip,
  assigneeNames,
  BlockedBadge,
  DueDateLabel,
  MilestoneBadge,
  PriorityBadge,
} from './taskBits';

/**
 * List view over the fetched top-level tasks (client sorting inside
 * DataTable). Row click opens the task detail slideover (Task 10) and
 * highlights the selected row.
 *
 * Enabled custom fields add one column each and can drive client-side
 * grouping over the returned list; the server-side field sort/filters are
 * part of the shared filter codec (ProjectFilterBar).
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
  /** Enabled project fields, in display order. */
  fields?: readonly ProjectCustomFieldRead[];
  groupByField?: ProjectCustomFieldRead | null;
  onGroupByChange?: (fieldId: number | null) => void;
  /** Multi-select is controlled by the page; omitted = no checkbox column. */
  selectedTaskIds?: ReadonlySet<number>;
  onSelectionChange?: (ids: Set<number>) => void;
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
  fields = [],
  groupByField = null,
  onGroupByChange,
  selectedTaskIds,
  onSelectionChange,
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
      id: 'flags',
      header: 'Flags',
      sortable: true,
      sortValue: (task) => Number(task.is_milestone) * 2 + Number(task.is_blocked),
      cell: (task) => (
        <span className="flex flex-wrap gap-1">
          <MilestoneBadge task={task} />
          <BlockedBadge task={task} />
        </span>
      ),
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
        assigneeNames(task) !== '' ? (
          <span className="inline-flex items-center gap-2">
            <AssigneeChip task={task} />
            <span>{assigneeNames(task)}</span>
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
    ...fields.map((projectField) => ({
      id: `custom-field-${projectField.field.id}`,
      header: projectField.field.name,
      sortable: true,
      sortValue: (task: TaskRead) =>
        customFieldSortValue(projectField.field, taskCustomFieldValue(task, projectField.field.id)),
      cell: (task: TaskRead) => (
        <span className="text-fg-muted">
          {formatCustomFieldValue(
            projectField.field,
            taskCustomFieldValue(task, projectField.field.id),
          )}
        </span>
      ),
    })),
  ];

  const renderCard = (task: TaskRead) => (
    <button
      type="button"
      onClick={() => onSelectTask(task)}
      className={`flex w-full flex-col gap-1.5 px-4 py-3 text-start touch-target focus-ring hover:bg-bg-muted ${task.id === selectedTaskId ? 'bg-accent-50' : ''}`}
    >
      <span className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-fg">{task.key}</span>
        <Badge variant="neutral">{task.status.name}</Badge>
        <MilestoneBadge task={task} />
        <BlockedBadge task={task} />
        <PriorityBadge priority={task.priority} />
      </span>
      <span className="text-fg">{task.title}</span>
      <span className="flex flex-wrap items-center gap-2 text-small text-fg-muted">
        {assigneeNames(task) !== '' ? (
          <>
            <AssigneeChip task={task} />
            <span>{assigneeNames(task)}</span>
          </>
        ) : (
          <span>Unassigned</span>
        )}
        <DueDateLabel dueDate={task.due_date} />
      </span>
      {fields.length > 0 ? (
        <span className="flex flex-wrap gap-x-3 gap-y-1 text-small text-fg-muted">
          {fields.map((projectField) => (
            <span key={projectField.field.id}>
              {projectField.field.name}:{' '}
              {formatCustomFieldValue(
                projectField.field,
                taskCustomFieldValue(task, projectField.field.id),
              )}
            </span>
          ))}
        </span>
      ) : null}
    </button>
  );

  const renderTable = (rows: readonly TaskRead[], caption: string) => (
    <DataTable
      columns={columns}
      data={[...rows]}
      keyExtractor={(task) => task.id}
      onRowClick={onSelectTask}
      rowClassName={(task) => (task.id === selectedTaskId ? 'bg-accent-50' : undefined)}
      loading={loading}
      error={error}
      onRetry={onRetry}
      caption={caption}
      emptyMessage="No tasks yet"
      {...(selectedTaskIds !== undefined
        ? {
            selectedKeys: selectedTaskIds as ReadonlySet<string | number>,
            onSelectionChange: onSelectionChange
              ? (keys: Set<string | number>) =>
                  onSelectionChange(
                    new Set([...keys].filter((key): key is number => typeof key === 'number')),
                  )
              : undefined,
            selectionLabel: (task: TaskRead) => 'Select ' + task.key,
          }
        : {})}
      renderCard={renderCard}
    />
  );

  const groupingControl =
    fields.length > 0 && onGroupByChange ? (
      <div className="max-w-xs">
        <SelectField
          id="group-by-field"
          label="Group by"
          value={groupByField === null ? '' : String(groupByField.field.id)}
          onChange={(next) => onGroupByChange(next === '' ? null : Number(next))}
          options={[
            { value: '', label: 'No grouping' },
            ...fields.map((projectField) => ({
              value: String(projectField.field.id),
              label: projectField.field.name,
            })),
          ]}
        />
      </div>
    ) : null;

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

  if (groupByField !== null && !loading && error == null) {
    const groups = groupTasksByCustomField(tasks, groupByField);
    return (
      <div className="space-y-4">
        {groupingControl}
        <div className="space-y-6">
          {groups.map((group) => {
            const headingId = `task-group-${groupByField.field.id}-${group.key}`;
            return (
              <section key={group.key} aria-labelledby={headingId}>
                <h3
                  id={headingId}
                  className="mb-2 flex items-center gap-2 text-sm font-semibold text-fg"
                >
                  {group.label}
                  <Badge variant="neutral">{group.tasks.length}</Badge>
                </h3>
                {renderTable(
                  group.tasks,
                  `Project tasks grouped by ${groupByField.field.name}: ${group.label}`,
                )}
              </section>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {groupingControl}
      {renderTable(tasks, 'Project tasks')}
    </div>
  );
}

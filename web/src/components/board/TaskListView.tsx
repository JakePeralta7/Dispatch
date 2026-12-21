import { Badge, Button, type Column, DataTable, EmptyState, SelectField } from '@ui';
import type { ProjectCustomFieldRead, TaskRead } from '../../api/hooks';
import {
  customFieldSortValue,
  formatCustomFieldValue,
  taskCustomFieldValue,
} from '../../features/custom-fields';
import {
  BASE_LIST_COLUMNS,
  columnLabel,
  defaultVisibleColumns,
  effectiveVisibleColumns,
  groupByOptions,
  groupTasks,
} from '../../features/saved-views';
import { formatDateTime, isOverdueDate } from '../../features/shared/dates';
import {
  ApprovalBadge,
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
 * Enabled custom fields add one column each. Visible columns, grouping and
 * sort all round-trip through the URL (EAB-83): grouping keeps each group's
 * rows together (the server ordered the page by the same key) and renders one
 * section per group; the column picker writes the `?columns=` allowlist.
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
  /** Grouping key (status/assignee/priority/due_date/field:<id>) or null. */
  groupBy?: string | null;
  onGroupByChange?: (groupBy: string | null) => void;
  /** Pinned list columns; empty means the default set. */
  visibleColumns?: readonly string[];
  onVisibleColumnsChange?: (columns: string[]) => void;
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
  groupBy = null,
  onGroupByChange,
  visibleColumns = [],
  onVisibleColumnsChange,
  selectedTaskIds,
  onSelectionChange,
}: TaskListViewProps) {
  const allColumns: Column<TaskRead>[] = [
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
          <ApprovalBadge task={task} />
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
      sortValue: (task) => assigneeNames(task),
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
    {
      id: 'start_date',
      header: 'Start',
      sortable: true,
      sortValue: (task) => task.start_date ?? '9999-12-31',
      cell: (task) => task.start_date ?? '—',
    },
    {
      id: 'estimate',
      header: 'Estimate',
      sortable: true,
      sortValue: (task) => task.estimate ?? Number.MAX_SAFE_INTEGER,
      cell: (task) => (task.estimate === null ? '—' : String(task.estimate)),
    },
    {
      id: 'created_at',
      header: 'Created',
      sortable: true,
      sortValue: (task) => task.created_at,
      cell: (task) => formatDateTime(task.created_at),
    },
    {
      id: 'updated_at',
      header: 'Updated',
      sortable: true,
      sortValue: (task) => task.updated_at,
      cell: (task) => formatDateTime(task.updated_at),
    },
    ...fields.map((projectField) => ({
      id: `field:${projectField.field.id}`,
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
  const columnChoices = [
    ...BASE_LIST_COLUMNS.map((column) => ({ id: column.id, label: column.label })),
    ...fields.map((projectField) => ({
      id: `field:${projectField.field.id}`,
      label: projectField.field.name,
    })),
  ];
  const knownColumnIds = new Set(columnChoices.map((choice) => choice.id));
  const requestedColumns = effectiveVisibleColumns(visibleColumns, fields).filter((id) =>
    knownColumnIds.has(id),
  );
  // A stale allowlist (a disabled field, an old URL) must never render a
  // zero-column table: fall back to the defaults when nothing is renderable.
  const shown = requestedColumns.length > 0 ? requestedColumns : defaultVisibleColumns(fields);
  const columns = allColumns.filter(
    (column) => column.id !== undefined && shown.includes(column.id),
  );
  const shownFieldEntries = fields.filter((projectField) =>
    shown.includes(`field:${projectField.field.id}`),
  );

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
        <ApprovalBadge task={task} />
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
      {shownFieldEntries.length > 0 ? (
        <span className="flex flex-wrap gap-x-3 gap-y-1 text-small text-fg-muted">
          {shownFieldEntries.map((projectField) => (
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

  const toggleColumn = (id: string, checked: boolean) => {
    if (onVisibleColumnsChange === undefined) return;
    const next = checked ? [...shown, id] : shown.filter((column) => column !== id);
    // One column is the minimum: an empty table has no headers or rows.
    if (next.length === 0) return;
    onVisibleColumnsChange(next);
  };

  const viewControls =
    onGroupByChange !== undefined || onVisibleColumnsChange !== undefined ? (
      <div className="flex flex-wrap items-end gap-3">
        {onGroupByChange !== undefined ? (
          <div className="w-full max-w-xs">
            <SelectField
              id="group-by"
              label="Group by"
              value={groupBy ?? ''}
              onChange={(next) => onGroupByChange(next === '' ? null : next)}
              options={[{ value: '', label: 'No grouping' }, ...groupByOptions(fields)]}
            />
          </div>
        ) : null}
        {onVisibleColumnsChange !== undefined ? (
          <details className="rounded-md border border-border bg-bg-surface px-3 py-2">
            <summary className="cursor-pointer text-sm font-medium text-fg">Columns</summary>
            <fieldset className="mt-2 grid grid-cols-2 gap-1.5" aria-label="Visible columns">
              {columnChoices.map((choice) => (
                <label
                  key={choice.id}
                  className="flex items-center gap-2 text-sm text-fg-muted"
                  htmlFor={`column-${choice.id}`}
                >
                  <input
                    id={`column-${choice.id}`}
                    type="checkbox"
                    checked={shown.includes(choice.id)}
                    onChange={(event) => toggleColumn(choice.id, event.target.checked)}
                  />
                  {choice.label} column
                </label>
              ))}
            </fieldset>
          </details>
        ) : null}
        {groupBy !== null ? (
          <p className="text-caption text-fg-muted">
            Grouped by {groupBy.startsWith('field:') ? columnLabel(groupBy, fields) : groupBy}
          </p>
        ) : null}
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

  const groups = groupTasks(tasks, groupBy, fields);
  if (groups.length > 0 && !loading && error == null) {
    return (
      <div className="space-y-4">
        {viewControls}
        <div className="space-y-6">
          {groups.map((group) => {
            const headingId = `task-group-${group.key}`;
            return (
              <section key={group.key} aria-labelledby={headingId}>
                <h3
                  id={headingId}
                  className="mb-2 flex items-center gap-2 text-sm font-semibold text-fg"
                >
                  {group.label}
                  <Badge variant="neutral">{group.tasks.length}</Badge>
                </h3>
                {renderTable(group.tasks, `Project tasks grouped: ${group.label}`)}
              </section>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {viewControls}
      {renderTable(tasks, 'Project tasks')}
    </div>
  );
}

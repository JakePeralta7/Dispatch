import {
  closestCorners,
  DndContext,
  type DragEndEvent,
  DragOverlay,
  type DragStartEvent,
  KeyboardSensor,
  PointerSensor,
  pointerWithin,
  type UniqueIdentifier,
  useDroppable,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import {
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import {
  Badge,
  Button,
  Input,
  Menu,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuTrigger,
  ScrollRow,
} from '@ui';
import { MoreHorizontal, Plus } from 'lucide-react';
import { type FormEvent, type ReactNode, useState } from 'react';
import { toast } from 'sonner';
import {
  type BoardColumn,
  type StatusSummary,
  type TaskMovePayload,
  type TaskRead,
  useCreateTask,
} from '../../api/hooks';
import {
  buildMovePayload,
  type DropInsertion,
  isNoOpMove,
  resolveDropInsertion,
  toColumnTaskIds,
} from '../../features/board/board';
import { AssigneeChip, DueDateLabel, PriorityBadge, SubtaskRollup, WatchingEye } from './taskBits';

/**
 * Kanban board: one column per project status, horizontal scroll via
 * ScrollRow, dnd-kit sortable drag with a keyboard sensor. Dropping only
 * computes neighbours; the optimistic cache update and rollback live in
 * the move mutation (see useMoveTask). Every card also carries the
 * "Move to status…" menu, the non-drag accessibility path, which builds
 * the same payload (append to the target column).
 */
export interface BoardViewProps {
  projectId: number;
  boardId: number;
  columns: readonly BoardColumn[];
  readOnly: boolean;
  readOnlyReason: string;
  /** Status filter shortcut highlight: non-matching columns dim. */
  highlightStatusId: number | null;
  onMoveRequest: (task: TaskRead, payload: TaskMovePayload) => void;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.';
}

function TaskCardMenu({
  task,
  statuses,
  readOnly,
  readOnlyReason,
  onMoveToStatus,
}: {
  task: TaskRead;
  statuses: readonly StatusSummary[];
  readOnly: boolean;
  readOnlyReason: string;
  onMoveToStatus: (task: TaskRead, statusId: number) => void;
}) {
  const label = `Task actions for ${task.key}`;
  if (readOnly) {
    return (
      <span title={readOnlyReason}>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          disabled
          aria-label={label}
          title={readOnlyReason}
        >
          <MoreHorizontal size={16} aria-hidden="true" />
        </Button>
      </span>
    );
  }
  // No pointerdown stopPropagation on this trigger: Radix opens menus on
  // pointerdown, and the drag sensor's distance constraint protects clicks.
  return (
    <Menu>
      <MenuTrigger asChild>
        <Button type="button" variant="ghost" size="icon" aria-label={label}>
          <MoreHorizontal size={16} aria-hidden="true" />
        </Button>
      </MenuTrigger>
      <MenuContent align="end">
        <MenuLabel>Move to status…</MenuLabel>
        {statuses.map((status) => (
          <MenuItem key={status.id} onSelect={() => onMoveToStatus(task, status.id)}>
            {status.name}
          </MenuItem>
        ))}
      </MenuContent>
    </Menu>
  );
}

function TaskCardBody({
  task,
  statuses,
  readOnly,
  readOnlyReason,
  onMoveToStatus,
  showMenu = true,
}: {
  task: TaskRead;
  statuses: readonly StatusSummary[];
  readOnly: boolean;
  readOnlyReason: string;
  onMoveToStatus: (task: TaskRead, statusId: number) => void;
  showMenu?: boolean;
}) {
  return (
    <div className="rounded-lg border border-border bg-bg-surface p-3 shadow-sm">
      <div className="flex items-start justify-between gap-2">
        <span className="text-caption font-medium text-fg-muted">{task.key}</span>
        <div className="flex items-center gap-1">
          <PriorityBadge priority={task.priority} />
          {showMenu ? (
            <TaskCardMenu
              task={task}
              statuses={statuses}
              readOnly={readOnly}
              readOnlyReason={readOnlyReason}
              onMoveToStatus={onMoveToStatus}
            />
          ) : null}
        </div>
      </div>
      <p className="mt-1 text-small font-medium text-fg">{task.title}</p>
      <div className="mt-2 flex flex-wrap items-center gap-3 text-caption">
        <AssigneeChip task={task} />
        <DueDateLabel dueDate={task.due_date} />
        <SubtaskRollup task={task} />
        <WatchingEye task={task} />
      </div>
    </div>
  );
}

function SortableTaskCard({
  task,
  statuses,
  readOnly,
  readOnlyReason,
  onMoveToStatus,
}: {
  task: TaskRead;
  statuses: readonly StatusSummary[];
  readOnly: boolean;
  readOnlyReason: string;
  onMoveToStatus: (task: TaskRead, statusId: number) => void;
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: task.id,
    disabled: readOnly,
  });
  return (
    <div
      ref={setNodeRef}
      style={{
        transform: transform ? `translate3d(${transform.x}px, ${transform.y}px, 0)` : undefined,
        transition,
        touchAction: 'none',
      }}
      className={isDragging ? 'opacity-40' : ''}
      {...attributes}
      {...listeners}
    >
      <TaskCardBody
        task={task}
        statuses={statuses}
        readOnly={readOnly}
        readOnlyReason={readOnlyReason}
        onMoveToStatus={onMoveToStatus}
      />
    </div>
  );
}

function QuickCreate({
  projectId,
  boardId,
  status,
  readOnly,
  readOnlyReason,
}: {
  projectId: number;
  boardId: number;
  status: StatusSummary;
  readOnly: boolean;
  readOnlyReason: string;
}) {
  const createTask = useCreateTask(projectId);
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState('');

  if (!open) {
    return (
      <Button
        type="button"
        variant="ghost"
        size="sm"
        disabled={readOnly}
        title={readOnly ? readOnlyReason : undefined}
        aria-label={`Add task to ${status.name}`}
        onClick={() => setOpen(true)}
      >
        <Plus size={16} aria-hidden="true" />
        Add task
      </Button>
    );
  }

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (!trimmed) return;
    createTask.mutate(
      { title: trimmed, status_id: status.id, board_id: boardId },
      {
        onSuccess: () => {
          setTitle('');
          setOpen(false);
        },
        onError: (error) => toast.error(errorMessage(error)),
      },
    );
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-2">
      <Input
        autoFocus
        aria-label={`New task title in ${status.name}`}
        placeholder="Task title"
        value={title}
        onChange={(event) => setTitle(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            setOpen(false);
            setTitle('');
          }
        }}
      />
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={!title.trim()} loading={createTask.isPending}>
          Create
        </Button>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => {
            setOpen(false);
            setTitle('');
          }}
        >
          Cancel
        </Button>
      </div>
    </form>
  );
}

function BoardColumnSection({
  projectId,
  boardId,
  column,
  statuses,
  readOnly,
  readOnlyReason,
  dimmed,
  onMoveToStatus,
}: {
  projectId: number;
  boardId: number;
  column: BoardColumn;
  statuses: readonly StatusSummary[];
  readOnly: boolean;
  readOnlyReason: string;
  dimmed: boolean;
  onMoveToStatus: (task: TaskRead, statusId: number) => void;
}) {
  const { setNodeRef, isOver } = useDroppable({
    id: `column-${column.status.id}`,
    disabled: readOnly,
    data: { statusId: column.status.id },
  });
  const overLimit = column.wip_limit !== null && column.task_count > column.wip_limit;
  return (
    <section
      aria-label={column.status.name}
      className={`flex w-72 shrink-0 flex-col rounded-lg border bg-bg-muted/40 ${
        isOver ? 'border-accent-500' : 'border-border'
      } ${dimmed ? 'opacity-40' : ''}`}
    >
      <header className="flex items-center gap-2 px-3 py-2">
        <span
          aria-hidden="true"
          style={column.status.color ? { backgroundColor: column.status.color } : undefined}
          className={`h-2.5 w-2.5 shrink-0 rounded-full ${
            column.status.color ? '' : 'border border-border bg-transparent'
          }`}
        />
        <h3 className="text-sm font-semibold text-fg">{column.status.name}</h3>
        <Badge variant={overLimit ? 'danger' : 'neutral'}>{column.task_count}</Badge>
        {column.wip_limit !== null ? (
          <span
            className={`text-caption ${overLimit ? 'font-semibold text-danger-700' : 'text-fg-muted'}`}
            title={
              overLimit
                ? `Over the WIP limit of ${column.wip_limit}`
                : `WIP limit ${column.wip_limit}`
            }
          >
            {column.wip_limit} WIP limit
          </span>
        ) : null}
      </header>
      <div ref={setNodeRef} className="flex min-h-24 flex-1 flex-col gap-2 px-2 pb-2">
        <SortableContext
          items={column.tasks.map((task) => task.id)}
          strategy={verticalListSortingStrategy}
        >
          {column.tasks.map((task) => (
            <SortableTaskCard
              key={task.id}
              task={task}
              statuses={statuses}
              readOnly={readOnly}
              readOnlyReason={readOnlyReason}
              onMoveToStatus={onMoveToStatus}
            />
          ))}
        </SortableContext>
        {column.tasks.length === 0 ? (
          <p className="px-1 text-caption text-fg-muted">No tasks</p>
        ) : null}
      </div>
      <div className="px-2 pb-2">
        <QuickCreate
          projectId={projectId}
          boardId={boardId}
          status={column.status}
          readOnly={readOnly}
          readOnlyReason={readOnlyReason}
        />
      </div>
    </section>
  );
}

export function BoardView({
  projectId,
  boardId,
  columns,
  readOnly,
  readOnlyReason,
  highlightStatusId,
  onMoveRequest,
}: BoardViewProps) {
  const statuses = columns.map((column) => column.status);
  const [activeTaskId, setActiveTaskId] = useState<UniqueIdentifier | null>(null);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 8 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const findTask = (taskId: number): TaskRead | undefined => {
    for (const column of columns) {
      const found = column.tasks.find((task) => task.id === taskId);
      if (found) return found;
    }
    return undefined;
  };

  const handleMoveToStatus = (task: TaskRead, toStatusId: number) => {
    if (readOnly) return;
    const columnIds = toColumnTaskIds(columns);
    const target = columnIds.find((column) => column.statusId === toStatusId);
    if (!target) return;
    const alreadyLast =
      task.status_id === toStatusId && target.taskIds[target.taskIds.length - 1] === task.id;
    if (alreadyLast) return;
    const withoutMoving = target.taskIds.filter((id) => id !== task.id);
    const payload = buildMovePayload({
      taskId: task.id,
      version: task.version,
      columns: columnIds,
      toStatusId,
      toIndex: withoutMoving.length,
    });
    if (payload) onMoveRequest(task, payload);
  };

  const handleDragStart = (event: DragStartEvent) => {
    setActiveTaskId(event.active.id);
  };

  const handleDragEnd = (event: DragEndEvent) => {
    setActiveTaskId(null);
    const { active, over } = event;
    if (!over || readOnly) return;
    const taskId = Number(active.id);
    const task = findTask(taskId);
    if (!task) return;
    const columnIds = toColumnTaskIds(columns);
    let insertion: DropInsertion | null = null;
    const overId = String(over.id);
    if (overId.startsWith('column-')) {
      const statusId = Number(overId.slice('column-'.length));
      insertion = resolveDropInsertion({
        columns: columnIds,
        taskId,
        overTaskId: null,
        overStatusId: statusId,
      });
    } else {
      const overTaskId = Number(over.id);
      const overColumn = columnIds.find((column) => column.taskIds.includes(overTaskId));
      if (!overColumn) return;
      insertion = resolveDropInsertion({
        columns: columnIds,
        taskId,
        overTaskId,
        overStatusId: overColumn.statusId,
      });
    }
    if (!insertion) return;
    if (isNoOpMove(columnIds, taskId, insertion.toStatusId, insertion.toIndex)) return;
    const payload = buildMovePayload({
      taskId,
      version: task.version,
      columns: columnIds,
      toStatusId: insertion.toStatusId,
      toIndex: insertion.toIndex,
    });
    if (payload) onMoveRequest(task, payload);
  };

  const activeTask = activeTaskId !== null ? findTask(Number(activeTaskId)) : undefined;

  const collisionDetection: typeof closestCorners = (args) => {
    const within = pointerWithin(args);
    return within.length > 0 ? within : closestCorners(args);
  };

  const columnSections: ReactNode = columns.map((column) => (
    <BoardColumnSection
      key={column.status.id}
      projectId={projectId}
      boardId={boardId}
      column={column}
      statuses={statuses}
      readOnly={readOnly}
      readOnlyReason={readOnlyReason}
      dimmed={highlightStatusId !== null && column.status.id !== highlightStatusId}
      onMoveToStatus={handleMoveToStatus}
    />
  ));

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={collisionDetection}
      onDragStart={handleDragStart}
      onDragEnd={handleDragEnd}
      onDragCancel={() => setActiveTaskId(null)}
    >
      <ScrollRow label="Board columns">{columnSections}</ScrollRow>
      <DragOverlay>
        {activeTask ? (
          <div className="w-72">
            <TaskCardBody
              task={activeTask}
              statuses={statuses}
              readOnly={readOnly}
              readOnlyReason={readOnlyReason}
              onMoveToStatus={handleMoveToStatus}
              showMenu={false}
            />
          </div>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}

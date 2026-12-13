import {
  DndContext,
  type DragEndEvent,
  type DragOverEvent,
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
import { type FormEvent, type ReactNode, useMemo, useRef, useState } from 'react';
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
  type ColumnTaskIds,
  containerOfTask,
  isAfterMidpoint,
  isNoOpMove,
  moveItemBetweenContainers,
  moveItemWithinContainer,
  type RectLike,
  resolveOverContainer,
  toColumnTaskIds,
} from '../../features/board/board';
import { AssigneeChip, DueDateLabel, PriorityBadge, SubtaskRollup, WatchingEye } from './taskBits';

/**
 * Kanban board: one column per project status, horizontal scroll via
 * ScrollRow, dnd-kit sortable drag with a keyboard sensor. A drag holds
 * LOCAL containers (seeded at drag start); drag-over switches the card
 * between containers live, and drop builds the payload from the final
 * local containers. The optimistic cache update and rollback live in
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
  tasks,
  statuses,
  readOnly,
  readOnlyReason,
  dimmed,
  onMoveToStatus,
}: {
  projectId: number;
  boardId: number;
  column: BoardColumn;
  tasks: readonly TaskRead[];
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
  const overLimit = column.wip_limit !== null && tasks.length > column.wip_limit;
  return (
    <section
      ref={setNodeRef}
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
        <Badge variant={overLimit ? 'danger' : 'neutral'}>{tasks.length}</Badge>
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
      <div className="flex min-h-24 flex-1 flex-col gap-2 px-2 pb-2">
        <SortableContext
          items={tasks.map((task) => task.id)}
          strategy={verticalListSortingStrategy}
        >
          {tasks.map((task) => (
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
        {tasks.length === 0 ? <p className="px-1 text-caption text-fg-muted">No tasks</p> : null}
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
  // Local containers (ordered task ids per status) held during a drag:
  // seeded from the columns query at drag start, switched between
  // containers on drag-over, and discarded on cancel. The optimistic
  // cache apply still happens at drop through the move mutation.
  const [localContainers, setLocalContainers] = useState<readonly ColumnTaskIds[] | null>(null);
  const dragSourceRef = useRef<{ taskId: number; statusId: number } | null>(null);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 8 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const taskById = useMemo(() => {
    const byId = new Map<number, TaskRead>();
    for (const column of columns) {
      for (const task of column.tasks) byId.set(task.id, task);
    }
    return byId;
  }, [columns]);
  const propContainers = useMemo(() => toColumnTaskIds(columns), [columns]);
  const displayContainers = localContainers ?? propContainers;

  const findTask = (taskId: number): TaskRead | undefined => taskById.get(taskId);

  const handleMoveToStatus = (task: TaskRead, toStatusId: number) => {
    if (readOnly) return;
    const target = propContainers.find((column) => column.statusId === toStatusId);
    if (!target) return;
    const alreadyLast =
      task.status_id === toStatusId && target.taskIds[target.taskIds.length - 1] === task.id;
    if (alreadyLast) return;
    const withoutMoving = target.taskIds.filter((id) => id !== task.id);
    const payload = buildMovePayload({
      taskId: task.id,
      version: task.version,
      columns: propContainers,
      toStatusId,
      toIndex: withoutMoving.length,
    });
    if (payload) onMoveRequest(task, payload);
  };

  const clearDragState = () => {
    dragSourceRef.current = null;
    setLocalContainers(null);
    setActiveTaskId(null);
  };

  /**
   * Move the active card into the over container (no-op when already
   * there). Pointer sensors insert before/after the over card by
   * midpoint; keyboard drags insert at the over card's index. Over an
   * empty column droppable appends.
   */
  const applyCrossContainerMove = (
    containers: readonly ColumnTaskIds[],
    taskId: number,
    overId: UniqueIdentifier,
    activatorEvent: Event,
    activeRect: RectLike | null,
    overRect: RectLike | null,
  ): readonly ColumnTaskIds[] => {
    const overInfo = resolveOverContainer(containers, overId);
    if (!overInfo) return containers;
    const current = containerOfTask(containers, taskId);
    if (!current || current.statusId === overInfo.statusId) return containers;
    const target = containers.find((container) => container.statusId === overInfo.statusId);
    if (!target) return containers;
    if (overInfo.taskId === null) {
      return moveItemBetweenContainers(
        containers,
        taskId,
        overInfo.statusId,
        target.taskIds.length,
      );
    }
    const overIndex = target.taskIds.indexOf(overInfo.taskId);
    if (overIndex < 0) return containers;
    const isKeyboard =
      typeof KeyboardEvent !== 'undefined' && activatorEvent instanceof KeyboardEvent;
    const afterMidpoint =
      !isKeyboard && activeRect !== null && overRect !== null
        ? isAfterMidpoint(activeRect, overRect)
        : false;
    return moveItemBetweenContainers(
      containers,
      taskId,
      overInfo.statusId,
      afterMidpoint ? overIndex + 1 : overIndex,
    );
  };

  const handleDragStart = (event: DragStartEvent) => {
    if (readOnly) return;
    const taskId = Number(event.active.id);
    const source = containerOfTask(propContainers, taskId);
    dragSourceRef.current = source ? { taskId, statusId: source.statusId } : null;
    setActiveTaskId(event.active.id);
    setLocalContainers(propContainers);
  };

  const handleDragOver = (event: DragOverEvent) => {
    if (readOnly || !event.over) return;
    const taskId = Number(event.active.id);
    const translated = event.active.rect.current.translated;
    const activeRect = translated ? { top: translated.top, bottom: translated.bottom } : null;
    const overRect = { top: event.over.rect.top, bottom: event.over.rect.bottom };
    const overId = event.over.id;
    const activatorEvent = event.activatorEvent;
    setLocalContainers((previous) =>
      previous
        ? applyCrossContainerMove(previous, taskId, overId, activatorEvent, activeRect, overRect)
        : previous,
    );
  };

  const handleDragEnd = (event: DragEndEvent) => {
    const taskId = Number(event.active.id);
    const task = findTask(taskId);
    const source = dragSourceRef.current;
    const containersAtEnd = localContainers ?? propContainers;
    clearDragState();
    if (readOnly || !task || !source) return;
    // Pointer outside every droppable: cancel, local state already restored.
    if (!event.over) return;
    let finalContainers = containersAtEnd;
    const overInfo = resolveOverContainer(finalContainers, event.over.id);
    if (!overInfo) return;
    const current = containerOfTask(finalContainers, taskId);
    if (!current) return;
    if (current.statusId !== overInfo.statusId) {
      // Crossed into a new container without a drag-over landing there.
      const translated = event.active.rect.current.translated;
      finalContainers = applyCrossContainerMove(
        finalContainers,
        taskId,
        event.over.id,
        event.activatorEvent,
        translated ? { top: translated.top, bottom: translated.bottom } : null,
        { top: event.over.rect.top, bottom: event.over.rect.bottom },
      );
    } else if (
      current.statusId === source.statusId &&
      overInfo.taskId !== null &&
      overInfo.taskId !== taskId
    ) {
      // Same-column drop: reorder within the column at the over card's slot.
      const columnNow = finalContainers.find(
        (container) => container.statusId === current.statusId,
      );
      const overIndex = columnNow ? columnNow.taskIds.indexOf(overInfo.taskId) : -1;
      if (overIndex >= 0) {
        finalContainers = moveItemWithinContainer(finalContainers, taskId, overIndex);
      }
    }
    const finalColumn = containerOfTask(finalContainers, taskId);
    if (!finalColumn) return;
    // The card's index in its final container is its post-removal index.
    const finalIndex = finalColumn.taskIds.indexOf(taskId);
    if (isNoOpMove(propContainers, taskId, finalColumn.statusId, finalIndex)) return;
    const payload = buildMovePayload({
      taskId,
      version: task.version,
      columns: finalContainers,
      toStatusId: finalColumn.statusId,
      toIndex: finalIndex,
    });
    if (payload) onMoveRequest(task, payload);
  };

  const activeTask = activeTaskId !== null ? findTask(Number(activeTaskId)) : undefined;

  const columnSections: ReactNode = columns.map((column) => {
    const orderedIds =
      displayContainers.find((container) => container.statusId === column.status.id)?.taskIds ?? [];
    const tasks = orderedIds.flatMap((id) => {
      const task = taskById.get(id);
      return task ? [task] : [];
    });
    return (
      <BoardColumnSection
        key={column.status.id}
        projectId={projectId}
        boardId={boardId}
        column={column}
        tasks={tasks}
        statuses={statuses}
        readOnly={readOnly}
        readOnlyReason={readOnlyReason}
        dimmed={highlightStatusId !== null && column.status.id !== highlightStatusId}
        onMoveToStatus={handleMoveToStatus}
      />
    );
  });

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={pointerWithin}
      onDragStart={handleDragStart}
      onDragOver={handleDragOver}
      onDragEnd={handleDragEnd}
      onDragCancel={clearDragState}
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

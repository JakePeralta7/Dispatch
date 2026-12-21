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
import { Badge, Button, Input, Menu, MenuContent, MenuItem, MenuLabel, MenuTrigger } from '@ui';
import { MoreHorizontal, Plus } from 'lucide-react';
import {
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type StatusSummary,
  type TaskPriority,
  type TaskRead,
  useCreateTask,
} from '../../api/hooks';
import {
  type BoardColumn,
  buildMovePayload,
  type ColumnTaskIds,
  containerOfTask,
  isNoOpMove,
  isPointerBelowMidpoint,
  moveActiveToOver,
  type RectLike,
  resolveOverContainer,
  type TaskMovePayload,
  toColumnTaskIds,
} from '../../features/board/board';
import {
  ApprovalBadge,
  AssigneeChip,
  AttachmentCount,
  BlockedBadge,
  DueDateLabel,
  MilestoneBadge,
  PriorityBadge,
  SubtaskRollup,
  WatchingEye,
} from './taskBits';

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
  /** Open a task's detail (card click / Enter / menu Open). Optional: board
   *  hosts without a detail surface simply omit it. */
  onOpenTask?: (taskId: number) => void;
  /** Multi-select mode: cards toggle selection instead of opening/dragging. */
  selectionMode?: boolean;
  selectedTaskIds?: ReadonlySet<number>;
  onToggleTaskSelection?: (taskId: number) => void;
}

function TaskCardMenu({
  task,
  statuses,
  readOnly,
  readOnlyReason,
  onMoveToStatus,
  onOpenTask,
}: {
  task: TaskRead;
  statuses: readonly StatusSummary[];
  readOnly: boolean;
  readOnlyReason: string;
  onMoveToStatus: (task: TaskRead, statusId: number) => void;
  onOpenTask?: (taskId: number) => void;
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
        {onOpenTask ? <MenuItem onSelect={() => onOpenTask(task.id)}>Open</MenuItem> : null}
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

/* Signal bar: only the two highest priorities spend color; everything
   else keeps the plain border so the bar stays meaningful. */
const PRIORITY_BAR_COLORS: Record<TaskPriority, string> = {
  urgent: 'hsl(var(--danger-500))',
  high: 'hsl(var(--warning-500))',
  medium: 'hsl(var(--border-default))',
  low: 'hsl(var(--border-default))',
  none: 'hsl(var(--border-default))',
};

function TaskCardBody({
  task,
  statuses,
  readOnly,
  readOnlyReason,
  onMoveToStatus,
  onOpenTask,
  showMenu = true,
  selectionMode = false,
  selected = false,
  onToggleSelection,
}: {
  task: TaskRead;
  statuses: readonly StatusSummary[];
  readOnly: boolean;
  readOnlyReason: string;
  onMoveToStatus: (task: TaskRead, statusId: number) => void;
  onOpenTask?: (taskId: number) => void;
  showMenu?: boolean;
  selectionMode?: boolean;
  selected?: boolean;
  onToggleSelection?: (taskId: number) => void;
}) {
  return (
    <div
      style={{ borderLeftColor: PRIORITY_BAR_COLORS[task.priority] }}
      className="rounded-md border border-border border-l-2 bg-bg-surface p-3 shadow-sm"
    >
      <div className="flex items-start justify-between gap-2">
        <span className="flex items-center gap-2">
          {selectionMode ? (
            <input
              type="checkbox"
              aria-label={'Select ' + task.key}
              checked={selected}
              onChange={() => onToggleSelection?.(task.id)}
              onClick={(event) => event.stopPropagation()}
              className="size-4 cursor-pointer rounded border border-control bg-bg-surface accent-accent-500 focus-ring"
            />
          ) : null}
          <span className="font-mono text-caption font-medium tabular-nums text-fg-muted">
            {task.key}
          </span>
        </span>
        <div className="flex items-center gap-1">
          <MilestoneBadge task={task} />
          <BlockedBadge task={task} />
          <ApprovalBadge task={task} />
          <PriorityBadge priority={task.priority} />
          {showMenu ? (
            <TaskCardMenu
              task={task}
              statuses={statuses}
              readOnly={readOnly}
              readOnlyReason={readOnlyReason}
              onMoveToStatus={onMoveToStatus}
              onOpenTask={onOpenTask}
            />
          ) : null}
        </div>
      </div>
      <p className="mt-1 text-small font-medium text-fg">{task.title}</p>
      <div className="mt-2 flex flex-wrap items-center gap-3 text-caption">
        <AssigneeChip task={task} />
        <DueDateLabel dueDate={task.due_date} />
        <SubtaskRollup task={task} />
        <AttachmentCount task={task} />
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
  onOpenTask,
  selectionMode = false,
  selected = false,
  onToggleSelection,
}: {
  task: TaskRead;
  statuses: readonly StatusSummary[];
  readOnly: boolean;
  readOnlyReason: string;
  onMoveToStatus: (task: TaskRead, statusId: number) => void;
  onOpenTask?: (taskId: number) => void;
  selectionMode?: boolean;
  selected?: boolean;
  onToggleSelection?: (taskId: number) => void;
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: task.id,
    disabled: readOnly || selectionMode,
  });
  // A genuine click (pointerdown/up within the PointerSensor distance
  // constraint) never starts a drag, so its click opens the detail. A
  // drag ends with a click-like pointerup whose click event must NOT
  // open: remember when the last drag ended and swallow clicks landing
  // immediately after it.
  const wasDraggingRef = useRef(false);
  const lastDragEndedAtRef = useRef(0);
  useEffect(() => {
    if (isDragging) {
      wasDraggingRef.current = true;
    } else if (wasDraggingRef.current) {
      wasDraggingRef.current = false;
      lastDragEndedAtRef.current = Date.now();
    }
  }, [isDragging]);

  const handleClick = (event: ReactMouseEvent<HTMLDivElement>) => {
    if (selectionMode) {
      const origin = event.target as HTMLElement;
      if (!event.currentTarget.contains(origin)) return;
      if (origin.closest('button') !== null) return;
      onToggleSelection?.(task.id);
      return;
    }
    if (!onOpenTask || isDragging) return;
    if (Date.now() - lastDragEndedAtRef.current < 500) return;
    // The card menu trigger lives inside the card; its clicks open the
    // menu, never the detail. Menu content renders in a Radix portal
    // outside this DOM node but inside this React tree, so also require
    // the target to be a DOM descendant of the card.
    const origin = event.target as HTMLElement;
    if (!event.currentTarget.contains(origin)) return;
    if (origin.closest('button') !== null) return;
    onOpenTask(task.id);
  };

  // Keyboard pattern (documented choice): the sortable node carries
  // role="button" from dnd-kit, whose KeyboardSensor would otherwise
  // claim BOTH Enter and Space to lift/drop a drag. Native button
  // semantics cannot share both keys, so Enter opens the detail when
  // not dragging (and drops the card when a keyboard drag is active,
  // matching the sensor), while Space keeps dnd-kit's lift/drop role
  // for sortable keyboard operation.
  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const origin = event.target as HTMLElement;
    if (!event.currentTarget.contains(origin)) return;
    if (origin.closest('button') !== null) return;
    if (event.key === 'Enter' && selectionMode) {
      event.preventDefault();
      event.stopPropagation();
      onToggleSelection?.(task.id);
      return;
    }
    if (event.key === 'Enter' && !isDragging && onOpenTask) {
      event.preventDefault();
      event.stopPropagation();
      onOpenTask?.(task.id);
      return;
    }
    listeners?.onKeyDown?.(event);
  };

  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: the sortable attributes spread below put role="button" and tabIndex on this node; the explicit handlers are the card-open affordance.
    <div
      ref={setNodeRef}
      style={{
        transform: transform ? `translate3d(${transform.x}px, ${transform.y}px, 0)` : undefined,
        transition,
        touchAction: 'none',
      }}
      className={
        isDragging ? 'opacity-40' : selectionMode || onOpenTask ? 'cursor-pointer' : undefined
      }
      // Selection mode is not a button: the card only hosts a checkbox, so
      // the sortable role/tabIndex/listeners are dropped to avoid nesting
      // interactive controls (axe nested-interactive).
      {...(selectionMode ? {} : attributes)}
      {...(selectionMode ? {} : listeners)}
      onClick={handleClick}
      onKeyDown={handleKeyDown}
    >
      <TaskCardBody
        task={task}
        statuses={statuses}
        readOnly={readOnly}
        readOnlyReason={readOnlyReason}
        onMoveToStatus={onMoveToStatus}
        onOpenTask={onOpenTask}
        selectionMode={selectionMode}
        selected={selected}
        onToggleSelection={onToggleSelection}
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
        onError: (error) =>
          toast.error(errorMessage(error, 'Something went wrong. Please try again.')),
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
  onOpenTask,
  selectionMode = false,
  selectedTaskIds,
  onToggleTaskSelection,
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
  onOpenTask?: (taskId: number) => void;
  selectionMode?: boolean;
  selectedTaskIds?: ReadonlySet<number>;
  onToggleTaskSelection?: (taskId: number) => void;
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
      className={`flex w-full flex-col rounded-md border bg-bg-muted/40 md:min-w-72 md:flex-1 md:basis-72 ${
        isOver ? 'border-accent-500' : 'border-border'
      } ${dimmed ? 'opacity-40' : ''}`}
    >
      <header className="flex items-center gap-2 border-b border-border px-3 py-2">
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
              onOpenTask={onOpenTask}
              selectionMode={selectionMode}
              selected={selectedTaskIds?.has(task.id) ?? false}
              onToggleSelection={onToggleTaskSelection}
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
  onOpenTask,
  selectionMode = false,
  selectedTaskIds,
  onToggleTaskSelection,
}: BoardViewProps) {
  const statuses = columns.map((column) => column.status);
  const [activeTaskId, setActiveTaskId] = useState<UniqueIdentifier | null>(null);
  // Local containers (ordered task ids per status) held during a drag:
  // seeded from the columns query at drag start, switched between
  // containers on drag-over, and discarded on cancel. The optimistic
  // cache apply still happens at drop through the move mutation.
  const [localContainers, setLocalContainers] = useState<readonly ColumnTaskIds[] | null>(null);
  // Final slot of the last completed drag, held until the prop containers
  // reflect the move (see handleDragEnd). Null while idle/dragging.
  const [pendingDrop, setPendingDrop] = useState<{
    taskId: number;
    statusId: number;
    index: number;
  } | null>(null);
  const [activatorWidth, setActivatorWidth] = useState<number | undefined>(undefined);
  // Last applied over+insertAfter key: unchanged overs are no-ops so
  // drag-over streams do not churn local state on every pointer move.
  const lastOverRef = useRef<string | null>(null);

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

  // Release the held final arrangement once the move mutation's optimistic
  // update (or its rollback) reaches the prop containers; the timeout is a
  // safety net for refetch timing differences.
  useEffect(() => {
    if (!pendingDrop) return;
    const landed =
      propContainers.find((c) => c.statusId === pendingDrop.statusId)?.taskIds[
        pendingDrop.index
      ] === pendingDrop.taskId;
    const stillPresent = propContainers.some((c) => c.taskIds.includes(pendingDrop.taskId));
    if (landed || !stillPresent) {
      setPendingDrop(null);
      setLocalContainers(null);
      return;
    }
    const timer = setTimeout(() => {
      setPendingDrop(null);
      setLocalContainers(null);
    }, 1500);
    return () => clearTimeout(timer);
  }, [propContainers, pendingDrop]);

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
    lastOverRef.current = null;
    setLocalContainers(null);
    setActiveTaskId(null);
    setPendingDrop(null);
    setActivatorWidth(undefined);
  };

  /**
   * Resolve a droppable to its container/card plus the midpoint
   * decision. The current pointer Y is the ACTIVATION-time clientY plus
   * the event's total movement delta (delta.y) — never the stale
   * activation Y alone. Keyboard activators have no clientY and insert
   * before the over card.
   */
  const toOverTarget = (
    containers: readonly ColumnTaskIds[],
    overId: UniqueIdentifier,
    activatorEvent: Event,
    deltaY: number,
    overRect: RectLike,
  ) => {
    const overInfo = resolveOverContainer(containers, overId);
    if (!overInfo) return null;
    const maybeClientY = (activatorEvent as { clientY?: unknown }).clientY;
    const activatorClientY = typeof maybeClientY === 'number' ? maybeClientY : undefined;
    return {
      ...overInfo,
      insertAfter: isPointerBelowMidpoint(activatorClientY, deltaY, {
        top: overRect.top,
        height: overRect.bottom - overRect.top,
      }),
    };
  };

  const handleDragStart = (event: DragStartEvent) => {
    if (readOnly || selectionMode) return;
    lastOverRef.current = null;
    setPendingDrop(null);
    setActivatorWidth(event.active.rect.current.initial?.width);
    setActiveTaskId(event.active.id);
    setLocalContainers(propContainers);
  };

  const handleDragOver = (event: DragOverEvent) => {
    if (readOnly || selectionMode || !event.over || !localContainers) return;
    const taskId = Number(event.active.id);
    const overRect = { top: event.over.rect.top, bottom: event.over.rect.bottom };
    const target = toOverTarget(
      localContainers,
      event.over.id,
      event.activatorEvent,
      event.delta.y,
      overRect,
    );
    if (!target) return;
    const key = `${taskId}:${String(event.over.id)}:${target.insertAfter ? 'after' : 'before'}`;
    // Check-and-set OUTSIDE the state updater: updaters must stay pure
    // (React may double-invoke them in dev StrictMode, which would let
    // a ref mutated inside swallow the very first live move).
    if (lastOverRef.current === key) return;
    lastOverRef.current = key;
    setLocalContainers((previous) =>
      previous
        ? moveActiveToOver(previous, taskId, target.statusId, target.taskId, target.insertAfter)
        : previous,
    );
  };

  const handleDragEnd = (event: DragEndEvent) => {
    const taskId = Number(event.active.id);
    const task = findTask(taskId);
    const containersAtEnd = localContainers ?? propContainers;
    if (readOnly || selectionMode || !task || !event.over) {
      clearDragState();
      return;
    }
    // Final position through the SAME reducer as drag-over, so the drop
    // lands on the final hovered slot (source-container reordering and
    // any post-entry movement blur included).
    const overRect = { top: event.over.rect.top, bottom: event.over.rect.bottom };
    const target = toOverTarget(
      containersAtEnd,
      event.over.id,
      event.activatorEvent,
      event.delta.y,
      overRect,
    );
    if (!target) {
      clearDragState();
      return;
    }
    const finalContainers = moveActiveToOver(
      containersAtEnd,
      taskId,
      target.statusId,
      target.taskId,
      target.insertAfter,
    );
    const finalColumn = containerOfTask(finalContainers, taskId);
    if (!finalColumn) {
      clearDragState();
      return;
    }
    // The card's index in its final container is its post-removal index.
    const finalIndex = finalColumn.taskIds.indexOf(taskId);
    if (isNoOpMove(propContainers, taskId, finalColumn.statusId, finalIndex)) {
      clearDragState();
      return;
    }
    const payload = buildMovePayload({
      taskId,
      version: task.version,
      columns: finalContainers,
      toStatusId: finalColumn.statusId,
      toIndex: finalIndex,
    });
    if (!payload) {
      clearDragState();
      return;
    }
    // Keep the final local arrangement mounted until the optimistic cache
    // update lands (pending-drop effect above): clearing it here renders the
    // source at its origin for a frame, and the overlay drop animation then
    // flies the card back there before it snaps to the destination.
    lastOverRef.current = null;
    setActiveTaskId(null);
    setActivatorWidth(undefined);
    setPendingDrop({ taskId, statusId: finalColumn.statusId, index: finalIndex });
    onMoveRequest(task, payload);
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
        onOpenTask={onOpenTask}
        selectionMode={selectionMode}
        selectedTaskIds={selectedTaskIds}
        onToggleTaskSelection={onToggleTaskSelection}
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
      <section
        aria-label="Board columns"
        // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrollable region must be keyboard-focusable so sighted keyboard users can scroll it
        tabIndex={0}
        className="scrollbar-thin flex flex-col gap-3 pb-2 focus-ring md:flex-row md:overflow-x-auto"
      >
        {columnSections}
      </section>
      <DragOverlay>
        {activeTask ? (
          <div style={{ width: activatorWidth ?? 288 }}>
            <TaskCardBody
              task={activeTask}
              statuses={statuses}
              readOnly={readOnly}
              readOnlyReason={readOnlyReason}
              onMoveToStatus={handleMoveToStatus}
              onOpenTask={onOpenTask}
              showMenu={false}
            />
          </div>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}

import type { BoardColumn, BoardColumns, TaskMovePayload } from '../../api/hooks';

/**
 * Pure board-move helpers.kept free of React and dnd-kit so neighbour
 * computation can be unit-tested directly (jsdom pointer simulation for
 * drag-and-drop is unreliable and must not be faked).
 *
 * Index convention: a target index always addresses the target column
 * *after* the moving task has been removed from it. That list is what the
 * server sees as neighbours, and it makes same-column and cross-column
 * cases share one code path.
 */
export interface ColumnTaskIds {
  statusId: number;
  taskIds: readonly number[];
}

export function toColumnTaskIds(columns: readonly BoardColumn[]): ColumnTaskIds[] {
  return columns.map((column) => ({
    statusId: column.status.id,
    taskIds: column.tasks.map((task) => task.id),
  }));
}

function clampIndex(index: number, length: number): number {
  if (!Number.isFinite(index)) return length;
  return Math.max(0, Math.min(length, Math.trunc(index)));
}

/**
 * Build the POST /tasks/{id}/move body for inserting `taskId` at `toIndex`
 * (post-removal index) of the target column. Neighbour ids are omitted
 * rather than sent as null when the insertion point is at an edge; the
 * server generates the position key between the given neighbours (or at
 * the column end when neither is given). The card's current `version` is
 * always sent so a stale card surfaces as a 409 version_conflict.
 * Returns null when the task or the target column is unknown.
 */
export function buildMovePayload(args: {
  taskId: number;
  version: number;
  columns: readonly ColumnTaskIds[];
  toStatusId: number;
  toIndex: number;
}): TaskMovePayload | null {
  const { taskId, version, columns, toStatusId } = args;
  const taskKnown = columns.some((column) => column.taskIds.includes(taskId));
  if (!taskKnown) return null;
  const target = columns.find((column) => column.statusId === toStatusId);
  if (!target) return null;
  const withoutMoving = target.taskIds.filter((id) => id !== taskId);
  const index = clampIndex(args.toIndex, withoutMoving.length);
  const payload: TaskMovePayload = { status_id: toStatusId, version };
  const after = withoutMoving[index - 1];
  const before = withoutMoving[index];
  if (after !== undefined) payload.after_task_id = after;
  if (before !== undefined) payload.before_task_id = before;
  return payload;
}

/** True when the insertion would leave the card exactly where it is. */
export function isNoOpMove(
  columns: readonly ColumnTaskIds[],
  taskId: number,
  toStatusId: number,
  toIndex: number,
): boolean {
  const source = columns.find((column) => column.taskIds.includes(taskId));
  if (!source || source.statusId !== toStatusId) return false;
  return source.taskIds.indexOf(taskId) === toIndex;
}

/**
 * Optimistically apply a move (post-removal target index) to a board
 * columns payload, recomputing per-column task counts. The moved task
 * keeps its version/position_key until the server refetch replaces the
 * optimistic copy.
 */
export function applyMoveToColumns(
  data: BoardColumns,
  taskId: number,
  toStatusId: number,
  toIndex: number,
): BoardColumns {
  const target = data.columns.find((column) => column.status.id === toStatusId);
  if (!target) return data;
  let movingTask: BoardColumns['columns'][number]['tasks'][number] | undefined;
  for (const column of data.columns) {
    const found = column.tasks.find((task) => task.id === taskId);
    if (found) {
      movingTask = found;
      break;
    }
  }
  if (!movingTask) return data;
  const moved = { ...movingTask, status_id: toStatusId, status: target.status };
  const columns = data.columns.map((column) => {
    const tasks = column.tasks.filter((task) => task.id !== taskId);
    if (column.status.id === toStatusId) {
      const index = clampIndex(toIndex, tasks.length);
      tasks.splice(index, 0, moved);
    }
    return { ...column, tasks, task_count: tasks.length };
  });
  return { ...data, columns };
}

/** Optimistically apply a move payload (neighbours) to board columns. */
export function applyMovePayloadToColumns(
  data: BoardColumns,
  taskId: number,
  payload: TaskMovePayload,
): BoardColumns {
  const target = data.columns.find((column) => column.status.id === payload.status_id);
  if (!target) return data;
  const withoutMovingIds = target.tasks.filter((task) => task.id !== taskId).map((task) => task.id);
  let index: number;
  if (payload.before_task_id != null) {
    index = withoutMovingIds.indexOf(payload.before_task_id);
  } else if (payload.after_task_id != null) {
    index = withoutMovingIds.indexOf(payload.after_task_id) + 1;
  } else {
    index = withoutMovingIds.length;
  }
  if (index < 0) index = withoutMovingIds.length;
  return applyMoveToColumns(data, taskId, payload.status_id, index);
}

/** The container (status) currently holding a task, or null if unknown. */
export function containerOfTask(
  containers: readonly ColumnTaskIds[],
  taskId: number,
): ColumnTaskIds | null {
  return containers.find((container) => container.taskIds.includes(taskId)) ?? null;
}

/** Map a dnd-kit droppable id to its container (and over-card, when any). */
export function resolveOverContainer(
  containers: readonly ColumnTaskIds[],
  overId: string | number,
): { statusId: number; taskId: number | null } | null {
  if (typeof overId === 'string' && overId.startsWith('column-')) {
    const statusId = Number(overId.slice('column-'.length));
    if (!Number.isInteger(statusId)) return null;
    return containers.some((container) => container.statusId === statusId)
      ? { statusId, taskId: null }
      : null;
  }
  const taskId = Number(overId);
  if (!Number.isInteger(taskId)) return null;
  const container = containerOfTask(containers, taskId);
  return container ? { statusId: container.statusId, taskId } : null;
}

export interface RectLike {
  top: number;
  bottom: number;
}

/** True when the dragged card's centre sits below the over card's midpoint. */
export function isAfterMidpoint(activeRect: RectLike, overRect: RectLike): boolean {
  const activeCenter = (activeRect.top + activeRect.bottom) / 2;
  const overCenter = (overRect.top + overRect.bottom) / 2;
  return activeCenter > overCenter;
}

function insertInto(
  containers: readonly ColumnTaskIds[],
  taskId: number,
  targetStatusId: number,
  insertIndex: number,
): ColumnTaskIds[] {
  return containers.map((container) => {
    const without = container.taskIds.filter((id) => id !== taskId);
    if (container.statusId !== targetStatusId) {
      return { statusId: container.statusId, taskIds: without };
    }
    const index = clampIndex(insertIndex, without.length);
    const taskIds = [...without];
    taskIds.splice(index, 0, taskId);
    return { statusId: container.statusId, taskIds };
  });
}

/**
 * Move a task into a DIFFERENT container at `insertIndex` (post-removal
 * coordinates in the target container). Same-container targets are a
 * no-op returning the input unchanged: within-column reordering happens
 * at drag end via moveItemWithinContainer, while drag-over only switches
 * containers. Unknown task/status also returns the input unchanged.
 */
export function moveItemBetweenContainers(
  containers: readonly ColumnTaskIds[],
  taskId: number,
  targetStatusId: number,
  insertIndex: number,
): readonly ColumnTaskIds[] {
  const source = containerOfTask(containers, taskId);
  const target = containers.find((container) => container.statusId === targetStatusId);
  if (!source || !target || source.statusId === targetStatusId) return containers;
  return insertInto(containers, taskId, targetStatusId, insertIndex);
}

/**
 * Reorder a task within its own container at `toIndex` (post-removal
 * coordinates). Used at drag end for same-column drops.
 */
export function moveItemWithinContainer(
  containers: readonly ColumnTaskIds[],
  taskId: number,
  toIndex: number,
): readonly ColumnTaskIds[] {
  const source = containerOfTask(containers, taskId);
  if (!source) return containers;
  return insertInto(containers, taskId, source.statusId, toIndex);
}

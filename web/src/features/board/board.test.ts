import { describe, expect, it } from 'vitest';
import type { BoardColumns, TaskRead } from '../../api/hooks';
import {
  applyMovePayloadToColumns,
  buildMovePayload,
  type ColumnTaskIds,
  isAfterMidpoint,
  isNoOpMove,
  moveItemBetweenContainers,
  moveItemWithinContainer,
  resolveOverContainer,
} from './board';

const columns: ColumnTaskIds[] = [
  { statusId: 10, taskIds: [1, 2, 3] },
  { statusId: 20, taskIds: [4, 5] },
  { statusId: 30, taskIds: [] },
];

const containers: ColumnTaskIds[] = [
  { statusId: 10, taskIds: [1, 2, 3] },
  { statusId: 20, taskIds: [4, 5] },
  { statusId: 30, taskIds: [] },
];

describe('buildMovePayload', () => {
  it('computes neighbours for a same-column downward move', () => {
    // Task 1 -> post-removal index 2 of [1,2,3] means after task 3.
    expect(
      buildMovePayload({ taskId: 1, version: 7, columns, toStatusId: 10, toIndex: 2 }),
    ).toEqual({ status_id: 10, version: 7, after_task_id: 3 });
  });

  it('computes neighbours for a same-column upward move', () => {
    // Task 3 -> index 0 means before task 1, no after neighbour.
    expect(
      buildMovePayload({ taskId: 3, version: 2, columns, toStatusId: 10, toIndex: 0 }),
    ).toEqual({ status_id: 10, version: 2, before_task_id: 1 });
  });

  it('computes neighbours for a middle same-column insertion', () => {
    expect(
      buildMovePayload({ taskId: 1, version: 1, columns, toStatusId: 10, toIndex: 1 }),
    ).toEqual({ status_id: 10, version: 1, after_task_id: 2, before_task_id: 3 });
  });

  it('appends cross-column with only the after neighbour (move-menu path)', () => {
    expect(
      buildMovePayload({ taskId: 1, version: 4, columns, toStatusId: 20, toIndex: 2 }),
    ).toEqual({ status_id: 20, version: 4, after_task_id: 5 });
  });

  it('inserts at the head of another column with only the before neighbour', () => {
    expect(
      buildMovePayload({ taskId: 1, version: 4, columns, toStatusId: 20, toIndex: 0 }),
    ).toEqual({ status_id: 20, version: 4, before_task_id: 4 });
  });

  it('sends no neighbours when appending to an empty column', () => {
    expect(
      buildMovePayload({ taskId: 1, version: 9, columns, toStatusId: 30, toIndex: 0 }),
    ).toEqual({ status_id: 30, version: 9 });
  });

  it('returns null for an unknown task or target column', () => {
    expect(
      buildMovePayload({ taskId: 99, version: 1, columns, toStatusId: 10, toIndex: 0 }),
    ).toBeNull();
    expect(
      buildMovePayload({ taskId: 1, version: 1, columns, toStatusId: 99, toIndex: 0 }),
    ).toBeNull();
  });
});

describe('moveItemBetweenContainers', () => {
  it('inserts before the first card of another column', () => {
    const next = moveItemBetweenContainers(containers, 1, 20, 0);
    expect(next).toEqual([
      { statusId: 10, taskIds: [2, 3] },
      { statusId: 20, taskIds: [1, 4, 5] },
      { statusId: 30, taskIds: [] },
    ]);
  });

  it('inserts after a card when the index is past its midpoint slot', () => {
    // Over card 4 (index 0); below-midpoint pointer => insert index 1.
    expect(isAfterMidpoint({ top: 90, bottom: 130 }, { top: 100, bottom: 140 })).toBe(false);
    expect(isAfterMidpoint({ top: 130, bottom: 170 }, { top: 100, bottom: 140 })).toBe(true);
    const next = moveItemBetweenContainers(containers, 1, 20, 1);
    expect(next[1]?.taskIds).toEqual([4, 1, 5]);
  });

  it('appends into an empty column', () => {
    const next = moveItemBetweenContainers(containers, 1, 30, 0);
    expect(next[2]?.taskIds).toEqual([1]);
    expect(next[0]?.taskIds).toEqual([2, 3]);
  });

  it('is a same-container no-op (drag-over never reorders within a column)', () => {
    expect(moveItemBetweenContainers(containers, 1, 10, 2)).toBe(containers);
  });

  it('returns the input unchanged for unknown task or status ids', () => {
    expect(moveItemBetweenContainers(containers, 99, 20, 0)).toBe(containers);
    expect(moveItemBetweenContainers(containers, 1, 99, 0)).toBe(containers);
  });
});

describe('moveItemWithinContainer', () => {
  it('moves a card down within its column (post-removal index)', () => {
    const next = moveItemWithinContainer(containers, 1, 2);
    expect(next[0]?.taskIds).toEqual([2, 3, 1]);
  });

  it('moves a card up within its column', () => {
    const next = moveItemWithinContainer(containers, 3, 0);
    expect(next[0]?.taskIds).toEqual([3, 1, 2]);
  });
});

describe('resolveOverContainer', () => {
  it('resolves a card id to its container and task id', () => {
    expect(resolveOverContainer(containers, 4)).toEqual({ statusId: 20, taskId: 4 });
  });

  it('resolves a column droppable id to an empty-target container', () => {
    expect(resolveOverContainer(containers, 'column-30')).toEqual({
      statusId: 30,
      taskId: null,
    });
  });

  it('returns null for unknown ids', () => {
    expect(resolveOverContainer(containers, 99)).toBeNull();
    expect(resolveOverContainer(containers, 'column-99')).toBeNull();
    expect(resolveOverContainer(containers, 'garbage')).toBeNull();
  });
});
describe('isNoOpMove', () => {
  it('detects the card already occupying the insertion slot', () => {
    expect(isNoOpMove(columns, 2, 10, 1)).toBe(true);
    expect(isNoOpMove(columns, 2, 10, 2)).toBe(false);
    expect(isNoOpMove(columns, 2, 20, 1)).toBe(false);
  });
});

function makeTask(id: number, statusId: number): TaskRead {
  const status = {
    id: statusId,
    name: `Status ${statusId}`,
    color: null,
    position_key: `k${statusId}`,
    category: statusId === 30 ? ('done' as const) : ('todo' as const),
    wip_limit: null,
    is_default: statusId === 10,
  };
  return {
    id,
    key: `DSP-${id}`,
    task_number: id,
    project_id: 1,
    workspace_id: 1,
    board_id: 7,
    parent_task_id: null,
    title: `Task ${id}`,
    description_json: null,
    description_text: '',
    priority: 'none',
    status,
    status_id: statusId,
    assignee: null,
    assignee_id: null,
    creator_id: 1,
    due_date: null,
    start_date: null,
    estimate: null,
    completed_at: null,
    position_key: `p${id}`,
    version: 3,
    custom_fields: null,
    subtask_total: 0,
    subtask_done: 0,
    watching: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  };
}

describe('applyMovePayloadToColumns', () => {
  it('moves the task, updates its status and recomputes counts', () => {
    const data: BoardColumns = {
      board_id: 7,
      project_id: 1,
      columns: [
        {
          status: makeTask(1, 10).status,
          wip_limit: null,
          task_count: 2,
          tasks: [makeTask(1, 10), makeTask(2, 10)],
        },
        {
          status: makeTask(3, 20).status,
          wip_limit: null,
          task_count: 1,
          tasks: [makeTask(3, 20)],
        },
      ],
    };
    const next = applyMovePayloadToColumns(data, 1, {
      status_id: 20,
      after_task_id: 3,
      version: 3,
    });
    expect(next.columns[0]?.tasks.map((t) => t.id)).toEqual([2]);
    expect(next.columns[0]?.task_count).toBe(1);
    expect(next.columns[1]?.tasks.map((t) => t.id)).toEqual([3, 1]);
    expect(next.columns[1]?.tasks[1]?.status_id).toBe(20);
  });
});

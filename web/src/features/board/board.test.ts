import { describe, expect, it } from 'vitest';
import type { TaskRead } from '../../api/types';
import {
  applyMovePayloadToColumns,
  type BoardColumns,
  buildMovePayload,
  type ColumnTaskIds,
  isNoOpMove,
  isPointerBelowMidpoint,
  moveActiveToOver,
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

describe('moveActiveToOver', () => {
  it('entry: inserts before the first card of another column', () => {
    const next = moveActiveToOver(containers, 1, 20, 4, false);
    expect(next).toEqual([
      { statusId: 10, taskIds: [2, 3] },
      { statusId: 20, taskIds: [1, 4, 5] },
      { statusId: 30, taskIds: [] },
    ]);
  });

  it('entry with pointer below midpoint inserts after the over card', () => {
    const next = moveActiveToOver(containers, 1, 20, 4, true);
    expect(next[1]?.taskIds).toEqual([4, 1, 5]);
    expect(next[0]?.taskIds).toEqual([2, 3]);
  });

  it('post-entry: moving over a later card in the entered column moves the slot there', () => {
    // Entry A->B over B's first card (before) lands at B index 0...
    const entered = moveActiveToOver(containers, 1, 20, 4, false);
    expect(entered[1]?.taskIds).toEqual([1, 4, 5]);
    // ...then hovering B's later card 5 (after) must move it after 5.
    // Round-1 drag-over returned state unchanged here (same-container
    // guard), freezing the entry index 0.
    const postEntry = moveActiveToOver(entered, 1, 20, 5, true);
    expect(postEntry[1]?.taskIds).toEqual([4, 5, 1]);
    // And before that same later card:
    const beforeLater = moveActiveToOver(entered, 1, 20, 5, false);
    expect(beforeLater[1]?.taskIds).toEqual([4, 1, 5]);
  });

  it('post-entry: over the entered column droppable appends to its end', () => {
    const entered = moveActiveToOver(containers, 1, 20, 4, false);
    const appended = moveActiveToOver(entered, 1, 20, null, false);
    expect(appended[1]?.taskIds).toEqual([4, 5, 1]);
  });

  it('post-entry: moving back up within the entered column', () => {
    const entered = moveActiveToOver(containers, 1, 20, 4, false);
    const atEnd = moveActiveToOver(entered, 1, 20, 5, true);
    expect(atEnd[1]?.taskIds).toEqual([4, 5, 1]);
    const backUp = moveActiveToOver(atEnd, 1, 20, 4, false);
    expect(backUp[1]?.taskIds).toEqual([1, 4, 5]);
  });

  it('re-entering the source column lands on the final hovered slot', () => {
    const entered = moveActiveToOver(containers, 1, 20, 4, false);
    const back = moveActiveToOver(entered, 1, 10, 3, true);
    expect(back[0]?.taskIds).toEqual([2, 3, 1]);
    expect(back[1]?.taskIds).toEqual([4, 5]);
  });

  it('same-container down-move uses without-active indices', () => {
    // [1,2,3], active 1 over card 3 after: without-active [2,3], insert at 2.
    const next = moveActiveToOver(containers, 1, 10, 3, true);
    expect(next[0]?.taskIds).toEqual([2, 3, 1]);
    // Over card 3 before: insert at its without-active index 1.
    const before = moveActiveToOver(containers, 1, 10, 3, false);
    expect(before[0]?.taskIds).toEqual([2, 1, 3]);
  });

  it('same-container up-move uses without-active indices', () => {
    // [1,2,3], active 3 over card 1 before: without-active [1,2], insert at 0.
    const next = moveActiveToOver(containers, 3, 10, 1, false);
    expect(next[0]?.taskIds).toEqual([3, 1, 2]);
    // After card 1: insert at 1.
    const after = moveActiveToOver(containers, 3, 10, 1, true);
    expect(after[0]?.taskIds).toEqual([1, 3, 2]);
  });

  it('appends into an empty destination column', () => {
    const next = moveActiveToOver(containers, 1, 30, null, false);
    expect(next[2]?.taskIds).toEqual([1]);
    expect(next[0]?.taskIds).toEqual([2, 3]);
  });

  it('returns the input unchanged for self-over and unknown ids', () => {
    expect(moveActiveToOver(containers, 1, 10, 1, false)).toBe(containers);
    expect(moveActiveToOver(containers, 99, 20, 4, false)).toBe(containers);
    expect(moveActiveToOver(containers, 1, 99, null, false)).toBe(containers);
    expect(moveActiveToOver(containers, 1, 20, 99, false)).toBe(containers);
  });

  it('derives payload neighbours from the final array in a post-entry scenario', () => {
    const entered = moveActiveToOver(containers, 1, 20, 4, false);
    const final = moveActiveToOver(entered, 1, 20, 5, false); // B = [4,1,5]
    expect(final[1]?.taskIds).toEqual([4, 1, 5]);
    const finalIndex = final[1]?.taskIds.indexOf(1) ?? -1;
    const payload = buildMovePayload({
      taskId: 1,
      version: 7,
      columns: final,
      toStatusId: 20,
      toIndex: finalIndex,
    });
    expect(payload).toEqual({ status_id: 20, version: 7, after_task_id: 4, before_task_id: 5 });
  });
});

describe('isPointerBelowMidpoint', () => {
  // Rect top 100, height 40 => midpoint 120. Activation Y is FIXED at
  // 100 (above midpoint): round-2 wiring compared this stale value
  // alone and would always answer false here.
  const rect = { top: 100, height: 40 };

  it('crosses the midpoint downward as deltaY grows (fixed activator Y)', () => {
    expect(isPointerBelowMidpoint(100, 0, rect)).toBe(false); // current 100
    expect(isPointerBelowMidpoint(100, 19, rect)).toBe(false); // current 119
    expect(isPointerBelowMidpoint(100, 20, rect)).toBe(false); // current 120 == midpoint
    expect(isPointerBelowMidpoint(100, 21, rect)).toBe(true); // current 121
    expect(isPointerBelowMidpoint(100, 300, rect)).toBe(true);
  });

  it('flips back above the midpoint on the same rect when delta shrinks', () => {
    expect(isPointerBelowMidpoint(100, 50, rect)).toBe(true); // current 150
    expect(isPointerBelowMidpoint(100, 10, rect)).toBe(false); // current 110, same rect
  });

  it('crosses upward with negative delta from a below-midpoint activation', () => {
    expect(isPointerBelowMidpoint(200, -79, rect)).toBe(true); // current 121
    expect(isPointerBelowMidpoint(200, -80, rect)).toBe(false); // current 120
    expect(isPointerBelowMidpoint(200, -100, rect)).toBe(false); // current 100
  });

  it('keyboard/undefined activator never inserts after, whatever the delta', () => {
    expect(isPointerBelowMidpoint(undefined, 0, rect)).toBe(false);
    expect(isPointerBelowMidpoint(undefined, 999, rect)).toBe(false);
    expect(isPointerBelowMidpoint(undefined, -999, rect)).toBe(false);
  });

  it('zero-height rect is safe: midpoint is its top', () => {
    const flat = { top: 100, height: 0 };
    expect(isPointerBelowMidpoint(100, 0, flat)).toBe(false);
    expect(isPointerBelowMidpoint(100, 1, flat)).toBe(true);
    expect(isPointerBelowMidpoint(100, -50, flat)).toBe(false);
    expect(isPointerBelowMidpoint(undefined, 50, flat)).toBe(false);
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
    approval_state: 'not_required',
    approval_pending: false,
    approval_approver_ids: [],
    my_approval_decision: null,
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
    assignees: [],
    creator_id: 1,
    due_date: null,
    start_date: null,
    estimate: null,
    reminder_lead_minutes: null,
    completed_at: null,
    position_key: `p${id}`,
    version: 3,
    custom_fields: null,
    is_milestone: false,
    is_blocked: false,
    blocked_by_count: 0,
    blocks_count: 0,
    subtask_total: 0,
    subtask_done: 0,
    attachment_count: 0,
    time_tracked_seconds: 0,
    tag_ids: [],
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

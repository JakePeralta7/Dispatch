import { describe, expect, it } from 'vitest';
import type { StatusSummary, TaskRead } from '../api/types';
import {
  axisTicks,
  computeTimelineRange,
  criticalPath,
  daysBetween,
  daysDelta,
  dependencyEdges,
  oneDateOnlyTasks,
  PX_PER_DAY,
  parseTimelineZoom,
  shiftTaskDates,
  shiftTimelineAnchor,
  taskBar,
  taskBarLabel,
  taskDateSpan,
  timelinePeriodLabel,
  timelineRows,
  timelineWindow,
  undatedTasks,
} from './timeline';

function status(id: number, name: string, category: StatusSummary['category'] = 'todo') {
  return {
    id,
    name,
    color: null,
    position_key: 'a',
    category,
    wip_limit: null,
    is_default: false,
  } satisfies StatusSummary;
}

function task(overrides: Partial<TaskRead> = {}): TaskRead {
  const taskStatus = overrides.status ?? status(10, 'Todo');
  return {
    id: 1,
    key: 'DSP-1',
    task_number: 1,
    project_id: 1,
    workspace_id: 1,
    approval_state: 'not_required',
    approval_pending: false,
    approval_approver_ids: [],
    my_approval_decision: null,
    board_id: 7,
    parent_task_id: null,
    title: 'Fix login',
    description_json: null,
    description_text: '',
    priority: 'none',
    status: taskStatus,
    status_id: taskStatus.id,
    assignee: null,
    assignee_id: null,
    assignees: [],
    blocked_by_count: 0,
    blocks_count: 0,
    blocked_by_task_ids: [],
    blocks_task_ids: [],
    is_blocked: false,
    is_milestone: false,
    reminder_lead_minutes: null,
    creator_id: 1,
    due_date: null,
    start_date: null,
    estimate: null,
    completed_at: null,
    position_key: 'p1',
    version: 1,
    custom_fields: null,
    custom_field_values: [],
    subtask_total: 0,
    subtask_done: 0,
    attachment_count: 0,
    time_tracked_seconds: 0,
    tag_ids: [],
    watching: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

describe('timeline date maths and zoom', () => {
  it('parses only known zooms and defaults to week', () => {
    expect(parseTimelineZoom('day')).toBe('day');
    expect(parseTimelineZoom('month')).toBe('month');
    expect(parseTimelineZoom('quarter')).toBe('week');
    expect(parseTimelineZoom(null)).toBe('week');
  });

  it('counts whole days across month and leap boundaries', () => {
    expect(daysBetween('2026-01-31', '2026-02-01')).toBe(1);
    expect(daysBetween('2024-02-28', '2024-03-01')).toBe(2);
    expect(daysBetween('2026-03-01', '2026-02-01')).toBe(-28);
    expect(daysBetween('2026-01-01', '2026-01-01')).toBe(0);
  });

  it('aligns the window to Monday and pages the anchor', () => {
    const window = timelineWindow('week', '2026-01-15'); // Thursday
    expect(window.start).toBe('2026-01-12');
    expect(shiftTimelineAnchor('week', '2026-01-15', 1)).toBe('2026-03-12');
    expect(shiftTimelineAnchor('week', '2026-01-15', -1)).toBe('2025-11-20');
  });

  it('expands the anchor window to cover dated tasks with padding', () => {
    const range = computeTimelineRange(
      [task({ start_date: '2025-12-01', due_date: '2026-02-10' })],
      'day',
      '2026-01-15',
    );
    expect(range.start).toBe('2025-11-28');
    expect(range.end).toBe('2026-02-13');
    expect(range.days).toBe(daysBetween(range.start, range.end) + 1);
    expect(range.width).toBe(range.days * PX_PER_DAY.day);
  });
});

describe('task bars', () => {
  it('spans start to due inclusive and normalises an inverted pair', () => {
    const span = taskDateSpan(task({ start_date: '2026-01-01', due_date: '2026-01-05' }));
    expect(span).toEqual({ start: '2026-01-01', end: '2026-01-05' });
    expect(taskDateSpan(task({ start_date: '2026-01-05', due_date: '2026-01-01' }))).toEqual({
      start: '2026-01-01',
      end: '2026-01-05',
    });
    expect(taskDateSpan(task())).toBeNull();
  });

  it('positions a bar from the range start at the zoom scale', () => {
    const bar = taskBar(
      task({ start_date: '2026-01-02', due_date: '2026-01-04' }),
      '2026-01-01',
      'week',
    );
    expect(bar).not.toBeNull();
    expect(bar?.left).toBe(PX_PER_DAY.week);
    expect(bar?.durationDays).toBe(3);
    expect(bar?.width).toBe(3 * PX_PER_DAY.week);
    expect(bar?.kind).toBe('bar');
  });

  it('marks due-only, start-only and milestone bars', () => {
    expect(taskBar(task({ due_date: '2026-01-02' }), '2026-01-01', 'day')?.kind).toBe('due-only');
    expect(taskBar(task({ start_date: '2026-01-02' }), '2026-01-01', 'day')?.kind).toBe(
      'start-only',
    );
    const milestone = taskBar(
      task({ due_date: '2026-01-02', is_milestone: true }),
      '2026-01-01',
      'day',
    );
    expect(milestone?.kind).toBe('milestone');
    expect(milestone?.width).toBe(0);
    expect(milestone?.left).toBe(PX_PER_DAY.day + PX_PER_DAY.day / 2);
    expect(taskBar(task(), '2026-01-01', 'day')).toBeNull();
  });

  it('anchors a milestone on its due date even when it also has a start', () => {
    const milestone = taskBar(
      task({ start_date: '2026-01-01', due_date: '2026-01-05', is_milestone: true }),
      '2026-01-01',
      'day',
    );
    expect(milestone?.left).toBe(4 * PX_PER_DAY.day + PX_PER_DAY.day / 2);
    expect(milestone?.start).toBe('2026-01-01');
    expect(milestone?.end).toBe('2026-01-05');
  });

  it('rounds pointer deltas to whole days', () => {
    expect(daysDelta(PX_PER_DAY.day * 2.4, 'day')).toBe(2);
    expect(daysDelta(-PX_PER_DAY.week * 1.6, 'week')).toBe(-2);
    expect(daysDelta(2, 'month')).toBe(1);
  });
});

describe('drag and resize patches', () => {
  it('moves both dates together', () => {
    expect(shiftTaskDates(task({ start_date: '2026-01-01', due_date: '2026-01-03' }), 2)).toEqual({
      start_date: '2026-01-03',
      due_date: '2026-01-05',
    });
  });

  it('moves the single known date', () => {
    expect(shiftTaskDates(task({ due_date: '2026-01-03' }), 1)).toEqual({
      due_date: '2026-01-04',
    });
    expect(shiftTaskDates(task({ start_date: '2026-01-03' }), -1)).toEqual({
      start_date: '2026-01-02',
    });
  });

  it('resizes one edge and clamps to the other date', () => {
    expect(
      shiftTaskDates(task({ start_date: '2026-01-01', due_date: '2026-01-03' }), 1, 'start'),
    ).toEqual({ start_date: '2026-01-02' });
    expect(
      shiftTaskDates(task({ start_date: '2026-01-01', due_date: '2026-01-03' }), 5, 'start'),
    ).toEqual({ start_date: '2026-01-03' });
    expect(
      shiftTaskDates(task({ start_date: '2026-01-01', due_date: '2026-01-03' }), -5, 'end'),
    ).toEqual({ due_date: '2026-01-01' });
    expect(shiftTaskDates(task({ due_date: '2026-01-03' }), -1, 'start')).toEqual({
      start_date: '2026-01-02',
    });
  });

  it('only moves a milestone due date and returns null for no-ops', () => {
    expect(
      shiftTaskDates(task({ due_date: '2026-01-03', is_milestone: true }), 2, 'start'),
    ).toEqual({ due_date: '2026-01-05' });
    expect(shiftTaskDates(task({ due_date: '2026-01-03' }), 0)).toBeNull();
    expect(shiftTaskDates(task(), 1)).toBeNull();
  });
});

describe('axis ticks', () => {
  it('labels each day and marks month starts', () => {
    const ticks = axisTicks('day', '2026-01-30', '2026-02-02');
    expect(ticks.map((tick) => tick.date)).toEqual([
      '2026-01-30',
      '2026-01-31',
      '2026-02-01',
      '2026-02-02',
    ]);
    expect(ticks[0]?.x).toBe(0);
    expect(ticks[2]?.x).toBe(2 * PX_PER_DAY.day);
    expect(ticks[2]?.major).toBe(true);
    expect(ticks[0]?.major).toBe(false);
  });

  it('labels weeks and months', () => {
    const weeks = axisTicks('week', '2026-01-05', '2026-01-26');
    expect(weeks.map((tick) => tick.date)).toEqual([
      '2026-01-05',
      '2026-01-12',
      '2026-01-19',
      '2026-01-26',
    ]);
    const months = axisTicks('month', '2026-01-15', '2026-03-02');
    expect(months.map((tick) => tick.date)).toEqual(['2026-02-01', '2026-03-01']);
    expect(months.map((tick) => tick.label)).toEqual(['Feb 2026', 'Mar 2026']);
  });

  it('renders a period label with the year once, repeating it across a year boundary', () => {
    expect(timelinePeriodLabel('2026-01-05', '2026-02-01')).toBe('Jan 5 - Feb 1, 2026');
    expect(timelinePeriodLabel('2025-12-20', '2026-01-10')).toBe('Dec 20, 2025 - Jan 10, 2026');
  });
});

describe('rows, dependencies and critical path', () => {
  it('flattens groups with headers and falls back when a field is gone', () => {
    const tasks = [
      task({ id: 1, status: status(10, 'Todo'), status_id: 10 }),
      task({ id: 2, status: status(20, 'Done', 'done'), status_id: 20 }),
    ];
    const grouped = timelineRows(tasks, 'status');
    expect(grouped.map((row) => row.kind)).toEqual(['group', 'task', 'group', 'task']);
    expect(grouped[0]).toMatchObject({ kind: 'group', label: 'Todo', count: 1 });
    expect(timelineRows(tasks, 'field:99', [])).toHaveLength(2);
    expect(timelineRows(tasks, null)).toHaveLength(2);
  });

  it('derives de-duplicated blocker edges among loaded tasks', () => {
    const tasks = [
      task({ id: 1, blocks_task_ids: [2] }),
      task({ id: 2, blocked_by_task_ids: [1], blocked_by_count: 1 }),
      task({ id: 3, blocked_by_task_ids: [99] }),
    ];
    expect(dependencyEdges(tasks)).toEqual([{ blockerId: 1, blockedId: 2, key: '1->2' }]);
  });

  it('finds the longest duration chain and tolerates cycles', () => {
    const tasks = [
      task({ id: 1, start_date: '2026-01-01', due_date: '2026-01-02' }),
      task({ id: 2, start_date: '2026-01-03', due_date: '2026-01-06' }),
      task({ id: 3, start_date: '2026-01-03', due_date: '2026-01-04' }),
    ];
    const edges = [
      { blockerId: 1, blockedId: 2, key: '1->2' },
      { blockerId: 1, blockedId: 3, key: '1->3' },
    ];
    const result = criticalPath(tasks, edges);
    expect([...result.taskIds].sort()).toEqual([1, 2]);
    expect([...result.edgeKeys]).toEqual(['1->2']);
    const cyclic = criticalPath(tasks, [...edges, { blockerId: 2, blockedId: 1, key: '2->1' }]);
    expect(cyclic.taskIds.size).toBeGreaterThan(0);
    expect(criticalPath(tasks, []).taskIds.size).toBe(0);
  });

  it('separates undated and one-date tasks and labels bars for screen readers', () => {
    const tasks = [
      task({ id: 1 }),
      task({ id: 2, due_date: '2026-01-02' }),
      task({
        id: 3,
        blocked_by_count: 2,
        is_blocked: true,
        blocks_count: 1,
        due_date: '2026-01-03',
      }),
    ];
    expect(undatedTasks(tasks).map((entry) => entry.id)).toEqual([1]);
    expect(oneDateOnlyTasks(tasks).map((entry) => entry.id)).toEqual([2, 3]);
    expect(taskBarLabel(tasks[2] as TaskRead)).toContain('due 2026-01-03');
    expect(taskBarLabel(tasks[2] as TaskRead)).toContain('blocked by 2 tasks');
    expect(taskBarLabel(tasks[2] as TaskRead)).toContain('blocks 1 task');
    expect(taskBarLabel(tasks[0] as TaskRead)).toContain('no start or due date');
  });
});

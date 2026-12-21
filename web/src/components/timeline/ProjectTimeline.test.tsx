import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { StatusSummary, TaskRead } from '../../api/types';
import { localTodayISO } from '../../features/shared/dates';
import { ProjectTimeline } from './ProjectTimeline';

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
    version: 3,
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

function renderTimeline(overrides: Partial<Parameters<typeof ProjectTimeline>[0]> = {}) {
  const onReschedule = vi.fn(async () => {});
  const props: Parameters<typeof ProjectTimeline>[0] = {
    tasks: [
      task({ id: 1, start_date: '2026-01-05', due_date: '2026-01-09' }),
      task({
        id: 2,
        key: 'DSP-2',
        title: 'Checkpoint',
        is_milestone: true,
        due_date: '2026-01-12',
      }),
      task({ id: 3, key: 'DSP-3', title: 'Undated' }),
      task({ id: 4, key: 'DSP-4', title: 'One day', due_date: '2026-01-06' }),
    ],
    loading: false,
    zoom: 'week',
    anchor: '2026-01-15',
    onZoomChange: vi.fn(),
    onAnchorChange: vi.fn(),
    onOpenTask: vi.fn(),
    canEdit: true,
    onReschedule,
    ...overrides,
  };
  const view = render(<ProjectTimeline {...props} />);
  return { ...view, onReschedule, props };
}

describe('ProjectTimeline', () => {
  it('renders bars, milestone markers and the undated section', () => {
    renderTimeline();
    expect(screen.getByTestId('timeline-bar-1')).toBeInTheDocument();
    expect(screen.getByTestId('timeline-milestone-2')).toBeInTheDocument();
    const undated = screen.getByTestId('timeline-undated');
    expect(undated).toHaveTextContent('Undated tasks');
    expect(undated).toHaveTextContent('DSP-3');
  });

  it('marks today when it falls inside the range', () => {
    renderTimeline({ anchor: localTodayISO() });
    expect(screen.getByTestId('timeline-today')).toBeInTheDocument();
  });

  it('drag-moves a bar and persists both dates', async () => {
    const { onReschedule } = renderTimeline();
    const handle = screen.getByTestId('timeline-task-1');
    fireEvent.pointerDown(handle, { button: 0, clientX: 100, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 124, pointerId: 1 });
    fireEvent.pointerUp(handle, { clientX: 124, pointerId: 1 });
    await waitFor(() =>
      expect(onReschedule).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }), {
        start_date: '2026-01-07',
        due_date: '2026-01-11',
      }),
    );
  });

  it('resize-end persists only the due date', async () => {
    const { onReschedule } = renderTimeline();
    const handle = screen.getByTestId('timeline-resize-end-1');
    fireEvent.pointerDown(handle, { button: 0, clientX: 100, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 112, pointerId: 1 });
    fireEvent.pointerUp(handle, { clientX: 112, pointerId: 1 });
    await waitFor(() =>
      expect(onReschedule).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }), {
        due_date: '2026-01-10',
      }),
    );
  });

  it('rolls the optimistic preview back when the server rejects the move', async () => {
    const onReschedule = vi.fn(async () => {
      throw new Error('version conflict');
    });
    renderTimeline({ onReschedule });
    const handle = screen.getByTestId('timeline-task-1');
    const bar = screen.getByTestId('timeline-bar-1');
    const originalLeft = bar.style.left;
    fireEvent.pointerDown(handle, { button: 0, clientX: 100, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 148, pointerId: 1 });
    expect(screen.getByTestId('timeline-bar-1').style.left).not.toBe(originalLeft);
    fireEvent.pointerUp(handle, { clientX: 148, pointerId: 1 });
    await waitFor(() => expect(screen.getByTestId('timeline-bar-1').style.left).toBe(originalLeft));
  });

  it('does not drag when the project is read-only', () => {
    const { onReschedule } = renderTimeline({
      canEdit: false,
      readOnlyReason: 'Viewers are read-only.',
    });
    const handle = screen.getByTestId('timeline-task-1');
    fireEvent.pointerDown(handle, { button: 0, clientX: 100, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 160, pointerId: 1 });
    fireEvent.pointerUp(handle, { clientX: 160, pointerId: 1 });
    expect(onReschedule).not.toHaveBeenCalled();
    expect(screen.getByText('Viewers are read-only.')).toBeInTheDocument();
  });

  it('offers a keyboard path through the date dialog', async () => {
    const { onReschedule } = renderTimeline();
    fireEvent.click(screen.getByTestId('timeline-task-1'));
    const due = await screen.findByLabelText(/Due date/);
    fireEvent.change(due, { target: { value: '2026-01-14' } });
    fireEvent.click(screen.getByTestId('timeline-editor-save'));
    await waitFor(() =>
      expect(onReschedule).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }), {
        due_date: '2026-01-14',
      }),
    );
    await waitFor(() => expect(screen.queryByLabelText(/Due date/)).not.toBeInTheDocument());
  });

  it('validates the dialog before writing', async () => {
    const { onReschedule } = renderTimeline();
    fireEvent.click(screen.getByTestId('timeline-task-1'));
    fireEvent.change(await screen.findByLabelText('Start date'), {
      target: { value: '2026-02-01' },
    });
    fireEvent.click(screen.getByTestId('timeline-editor-save'));
    expect(screen.getByText('The start date cannot be after the due date.')).toBeInTheDocument();
    expect(onReschedule).not.toHaveBeenCalled();
  });

  it('reports zoom, grouping and critical-path toggles', () => {
    const onZoomChange = vi.fn();
    const onGroupByChange = vi.fn();
    renderTimeline({ onZoomChange, onGroupByChange });
    fireEvent.click(screen.getByRole('tab', { name: 'Day' }));
    expect(onZoomChange).toHaveBeenCalledWith('day');
    fireEvent.change(screen.getByLabelText('Group by'), { target: { value: 'status' } });
    expect(onGroupByChange).toHaveBeenCalledWith('status');
    const critical = screen.getByRole('button', { name: 'Critical path' });
    expect(critical).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(critical);
    expect(critical).toHaveAttribute('aria-pressed', 'true');
  });

  it('draws dependency arrows between loaded tasks', () => {
    renderTimeline({
      tasks: [
        task({ id: 1, start_date: '2026-01-05', due_date: '2026-01-06' }),
        task({
          id: 2,
          start_date: '2026-01-08',
          due_date: '2026-01-09',
          blocked_by_task_ids: [1],
          blocked_by_count: 1,
          is_blocked: true,
        }),
      ],
    });
    expect(screen.getByTestId('timeline-edge-1->2')).toBeInTheDocument();
  });

  it('renders grouping headers from the saved-view key', () => {
    renderTimeline({
      tasks: [task({ id: 1, status: status(10, 'Todo'), status_id: 10, due_date: '2026-01-05' })],
      groupBy: 'status',
    });
    expect(screen.getByTestId('timeline-group-10')).toHaveTextContent('Todo');
  });

  it('keeps one-day bars clickable and only shows resize handles when wide enough', async () => {
    const week = renderTimeline({ zoom: 'week' });
    // One day at 12 px/day is narrower than two handles plus a click target.
    expect(screen.queryByTestId('timeline-resize-start-4')).toBeNull();
    expect(screen.queryByTestId('timeline-resize-end-4')).toBeNull();
    fireEvent.click(screen.getByTestId('timeline-task-4'));
    expect(await screen.findByLabelText('Start date')).toBeInTheDocument();
    week.unmount();

    renderTimeline({ zoom: 'day' });
    expect(screen.getByTestId('timeline-resize-start-4')).toBeInTheDocument();
    expect(screen.getByTestId('timeline-resize-end-4')).toBeInTheDocument();
  });

  it('marks bars touch-pan-y so a horizontal gesture is a drag, not a pan', () => {
    renderTimeline();
    expect(screen.getByTestId('timeline-bar-1').className).toContain('touch-pan-y');
  });

  it('cancels a drag on pointercancel without persisting', () => {
    const { onReschedule } = renderTimeline();
    const handle = screen.getByTestId('timeline-task-1');
    const originalLeft = screen.getByTestId('timeline-bar-1').style.left;
    fireEvent.pointerDown(handle, { button: 0, clientX: 100, pointerId: 1 });
    fireEvent.pointerMove(handle, { clientX: 148, pointerId: 1 });
    expect(screen.getByTestId('timeline-bar-1').style.left).not.toBe(originalLeft);
    fireEvent.pointerCancel(handle, { pointerId: 1 });
    expect(screen.getByTestId('timeline-bar-1').style.left).toBe(originalLeft);
    expect(onReschedule).not.toHaveBeenCalled();
  });

  it('drags a milestone with an earlier start by its due date', async () => {
    const { onReschedule } = renderTimeline({
      tasks: [
        task({
          id: 2,
          key: 'DSP-2',
          title: 'Checkpoint',
          is_milestone: true,
          start_date: '2026-01-01',
          due_date: '2026-01-12',
        }),
      ],
    });
    const marker = screen.getByTestId('timeline-milestone-2');
    fireEvent.pointerDown(marker, { button: 0, clientX: 100, pointerId: 1 });
    fireEvent.pointerMove(marker, { clientX: 112, pointerId: 1 });
    fireEvent.pointerUp(marker, { clientX: 112, pointerId: 1 });
    await waitFor(() =>
      expect(onReschedule).toHaveBeenCalledWith(expect.objectContaining({ id: 2 }), {
        due_date: '2026-01-13',
      }),
    );
  });

  it('shows a rejected save inside the dialog instead of behind the modal', async () => {
    const onReschedule = vi.fn(async () => {
      throw new Error('Version conflict: current version is 4.');
    });
    renderTimeline({ onReschedule });
    fireEvent.click(screen.getByTestId('timeline-task-1'));
    fireEvent.change(await screen.findByLabelText(/Due date/), {
      target: { value: '2026-01-14' },
    });
    fireEvent.click(screen.getByTestId('timeline-editor-save'));
    expect(await screen.findByText('Version conflict: current version is 4.')).toBeInTheDocument();
    expect(screen.getByLabelText(/Due date/)).toBeInTheDocument();
  });

  it('opens the task instead of the editor when read-only', () => {
    const onOpenTask = vi.fn();
    renderTimeline({ canEdit: false, onOpenTask });
    fireEvent.click(screen.getByTestId('timeline-task-1'));
    expect(onOpenTask).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }));
    expect(screen.queryByLabelText('Start date')).not.toBeInTheDocument();
  });

  it('renders loading, error and empty states in the narrow fallback', () => {
    const loading = renderTimeline({ loading: true });
    expect(
      within(screen.getByTestId('timeline-mobile')).getByTestId('timeline-loading'),
    ).toBeInTheDocument();
    loading.unmount();

    const onRetry = vi.fn();
    const failed = renderTimeline({ error: new Error('boom'), onRetry });
    const mobile = screen.getByTestId('timeline-mobile');
    expect(within(mobile).getByTestId('timeline-error')).toBeInTheDocument();
    fireEvent.click(within(mobile).getByRole('button', { name: 'Try again' }));
    expect(onRetry).toHaveBeenCalled();
    failed.unmount();

    renderTimeline({ tasks: [] });
    expect(
      within(screen.getByTestId('timeline-mobile')).getByTestId('timeline-empty'),
    ).toBeInTheDocument();
  });

  it('highlights the critical chain when enabled', () => {
    renderTimeline({
      tasks: [
        task({ id: 1, start_date: '2026-01-05', due_date: '2026-01-06' }),
        task({
          id: 2,
          start_date: '2026-01-08',
          due_date: '2026-01-12',
          blocked_by_task_ids: [1],
        }),
      ],
    });
    fireEvent.click(screen.getByRole('button', { name: 'Critical path' }));
    expect(screen.getByTestId('timeline-bar-1').className).toContain('ring-danger-600');
    expect(screen.getByTestId('timeline-bar-2').className).toContain('ring-danger-600');
  });

  it('windows day-zoom ticks horizontally for a decade-wide range', () => {
    renderTimeline({
      zoom: 'day',
      anchor: '2026-01-15',
      tasks: [task({ id: 1, due_date: '2016-01-01' })],
    });
    // Without horizontal windowing this range is ~3,800 day ticks per layer.
    expect(screen.getAllByTestId('timeline-tick').length).toBeLessThan(100);
    expect(screen.getAllByTestId('timeline-gridline').length).toBeLessThan(100);
  });

  it('windows rows so a large project renders only visible lanes', () => {
    const many = Array.from({ length: 200 }, (_, index) =>
      task({
        id: index + 1,
        key: `DSP-${index + 1}`,
        task_number: index + 1,
        due_date: '2026-01-05',
      }),
    );
    renderTimeline({ tasks: many });
    expect(screen.getByTestId('timeline-row-1')).toBeInTheDocument();
    expect(screen.queryByTestId('timeline-row-200')).toBeNull();
    fireEvent.scroll(screen.getByTestId('timeline-scroll'), { target: { scrollTop: 7000 } });
    expect(screen.getByTestId('timeline-row-170')).toBeInTheDocument();
    expect(screen.queryByTestId('timeline-row-1')).toBeNull();
  });
});

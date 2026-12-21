import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { TaskRead } from '../../api/types';
import { ProjectCalendar } from './ProjectCalendar';

function status(id: number, name: string) {
  return {
    id,
    name,
    color: null,
    position_key: 'a',
    category: 'todo' as const,
    wip_limit: null,
    is_default: false,
  };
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

class FakeDataTransfer {
  data: Record<string, string> = {};
  effectAllowed = '';
  dropEffect = '';
  setData(key: string, value: string) {
    this.data[key] = value;
  }
  getData(key: string) {
    return this.data[key] ?? '';
  }
}

function renderCalendar(overrides: Partial<Parameters<typeof ProjectCalendar>[0]> = {}) {
  const onReschedule = vi.fn(async () => {});
  const props = {
    tasks: [task({ due_date: '2026-01-05' }), task({ id: 2, key: 'DSP-2', title: 'Undated' })],
    loading: false,
    mode: 'month' as const,
    anchor: '2026-01-15',
    onModeChange: vi.fn(),
    onAnchorChange: vi.fn(),
    onOpenTask: vi.fn(),
    canReschedule: true,
    onReschedule,
    ...overrides,
  };
  const view = render(<ProjectCalendar {...props} />);
  return { ...view, onReschedule, props };
}

describe('ProjectCalendar', () => {
  it('places tasks on their due date and hints about undated ones', () => {
    renderCalendar();
    const day = screen.getByTestId('calendar-day-2026-01-05');
    expect(within(day).getByText('Fix login')).toBeInTheDocument();
    expect(screen.getByText(/1 task without a due date is hidden/)).toBeInTheDocument();
    expect(screen.getByText('January 2026')).toBeInTheDocument();
  });

  it('drops a dragged task onto another day', async () => {
    const { onReschedule } = renderCalendar();
    const grid = screen.getByTestId('calendar-grid');
    const dataTransfer = new FakeDataTransfer();
    fireEvent.dragStart(within(grid).getByTestId('calendar-task-1'), { dataTransfer });
    const target = within(grid).getByTestId('calendar-day-2026-01-07');
    fireEvent.dragOver(target, { dataTransfer });
    fireEvent.drop(target, { dataTransfer });
    await waitFor(() =>
      expect(onReschedule).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }), '2026-01-07'),
    );
  });

  it('ignores drops when rescheduling is not allowed', () => {
    const { onReschedule } = renderCalendar({ canReschedule: false });
    const grid = screen.getByTestId('calendar-grid');
    const dataTransfer = new FakeDataTransfer();
    fireEvent.dragStart(within(grid).getByTestId('calendar-task-1'), { dataTransfer });
    fireEvent.drop(within(grid).getByTestId('calendar-day-2026-01-07'), { dataTransfer });
    expect(onReschedule).not.toHaveBeenCalled();
  });

  it('offers a keyboard path through the reschedule dialog', async () => {
    const { onReschedule } = renderCalendar();
    fireEvent.click(
      within(screen.getByTestId('calendar-grid')).getByRole('button', {
        name: 'Reschedule DSP-1',
      }),
    );
    const input = await screen.findByLabelText('New due date');
    fireEvent.change(input, { target: { value: '2026-01-09' } });
    fireEvent.click(screen.getByTestId('calendar-reschedule-save'));
    await waitFor(() =>
      expect(onReschedule).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }), '2026-01-09'),
    );
  });

  it('keeps the dialog open when the server rejects the move', async () => {
    const onReschedule = vi.fn(async () => {
      throw new Error('version conflict');
    });
    renderCalendar({ onReschedule });
    fireEvent.click(
      within(screen.getByTestId('calendar-grid')).getByRole('button', {
        name: 'Reschedule DSP-1',
      }),
    );
    fireEvent.change(await screen.findByLabelText('New due date'), {
      target: { value: '2026-01-09' },
    });
    fireEvent.click(screen.getByTestId('calendar-reschedule-save'));
    await waitFor(() => expect(onReschedule).toHaveBeenCalled());
    expect(await screen.findByLabelText('New due date')).toBeInTheDocument();
  });

  it('retries after a conflict with the refreshed task version', async () => {
    const attempts: number[] = [];
    const onReschedule = vi.fn(async (moved: TaskRead) => {
      attempts.push(moved.version);
      if (attempts.length === 1) throw new Error('version conflict');
    });
    const { rerender, props } = renderCalendar({
      onReschedule,
      tasks: [task({ due_date: '2026-01-05', version: 3 })],
    });
    fireEvent.click(
      within(screen.getByTestId('calendar-grid')).getByRole('button', {
        name: 'Reschedule DSP-1',
      }),
    );
    fireEvent.change(await screen.findByLabelText('New due date'), {
      target: { value: '2026-01-09' },
    });
    fireEvent.click(screen.getByTestId('calendar-reschedule-save'));
    await waitFor(() => expect(attempts).toEqual([3]));
    // The page refetches after the 409; the dialog target follows the prop.
    rerender(
      <ProjectCalendar
        {...props}
        tasks={[task({ due_date: '2026-01-05', version: 4 })]}
        onReschedule={onReschedule}
      />,
    );
    fireEvent.click(screen.getByTestId('calendar-reschedule-save'));
    await waitFor(() => expect(attempts).toEqual([3, 4]));
  });

  it('drops the optimistic date once the refetched task changes', async () => {
    const onReschedule = vi.fn(async () => {});
    const { rerender, props } = renderCalendar({ onReschedule });
    const dataTransfer = new FakeDataTransfer();
    fireEvent.dragStart(
      within(screen.getByTestId('calendar-grid')).getByTestId('calendar-task-1'),
      { dataTransfer },
    );
    fireEvent.drop(
      within(screen.getByTestId('calendar-grid')).getByTestId('calendar-day-2026-01-07'),
      {
        dataTransfer,
      },
    );
    await waitFor(() =>
      expect(
        within(screen.getByTestId('calendar-day-2026-01-07')).getByText('Fix login'),
      ).toBeInTheDocument(),
    );
    // A later server value (external edit or realtime resync) is not masked.
    rerender(
      <ProjectCalendar
        {...props}
        tasks={[task({ due_date: '2026-01-09' }), task({ id: 2, key: 'DSP-2', title: 'Undated' })]}
      />,
    );
    expect(
      within(screen.getByTestId('calendar-day-2026-01-09')).getByText('Fix login'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId('calendar-day-2026-01-07')).queryByText('Fix login'),
    ).toBeNull();
  });

  it('renders the week layout and the reschedule error', () => {
    renderCalendar({ mode: 'week', rescheduleError: 'DSP-1 changed on the server.' });
    expect(screen.getByText('DSP-1 changed on the server.')).toBeInTheDocument();
    expect(
      within(screen.getByTestId('calendar-grid')).getAllByRole('heading', { level: 4 }).length,
    ).toBe(7);
  });
});

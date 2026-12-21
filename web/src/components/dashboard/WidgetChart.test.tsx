import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { WidgetDataRead } from '../../api/hooks';
import { WidgetChart } from './WidgetChart';

function widget(overrides: Partial<WidgetDataRead>): WidgetDataRead {
  return {
    widget_id: 1,
    kind: 'count',
    title: 'Tasks by status',
    total: 2,
    buckets: [],
    completion: [],
    overdue: null,
    workload: [],
    ...overrides,
  };
}

describe('WidgetChart', () => {
  it('renders a count breakdown as a captioned table with text counts', () => {
    render(
      <WidgetChart
        widget={widget({
          buckets: [
            { key: '1', label: 'Todo', count: 2 },
            { key: '2', label: 'Done', count: 1 },
          ],
        })}
      />,
    );
    const table = screen.getByRole('table', { name: /Tasks by status/ });
    expect(table).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'Todo' })).toBeInTheDocument();
    expect(screen.getByText('2 total')).toBeInTheDocument();
  });

  it('renders an empty count as a status message, not an empty table', () => {
    render(<WidgetChart widget={widget({ total: 0 })} />);
    expect(screen.getByRole('status')).toHaveTextContent('No matching tasks.');
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('renders completion buckets', () => {
    render(
      <WidgetChart
        widget={widget({
          kind: 'completion',
          title: 'Completed over time',
          completion: [
            { bucket: '2026-01-01', completed: 2 },
            { bucket: '2026-01-02', completed: 0 },
          ],
        })}
      />,
    );
    expect(screen.getByRole('table', { name: /Completed over time/ })).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: '2026-01-01' })).toBeInTheDocument();
  });

  it('renders overdue counts and the task table', () => {
    render(
      <WidgetChart
        widget={widget({
          kind: 'overdue',
          title: 'Overdue and upcoming',
          total: 2,
          overdue: {
            mode: 'overdue',
            overdue_count: 2,
            upcoming_count: 1,
            tasks: [
              {
                id: 11,
                key: 'DSP-11',
                title: 'Late task',
                project_id: 1,
                project_name: 'Ops',
                due_date: '2026-01-01',
                status_name: 'Todo',
                assignee_names: ['Alice'],
              },
            ],
          },
        })}
      />,
    );
    expect(screen.getAllByText('Overdue').length).toBeGreaterThan(0);
    expect(screen.getByRole('table', { name: /Overdue tasks/ })).toBeInTheDocument();
    expect(screen.getByText('DSP-11')).toBeInTheDocument();
    expect(screen.getByText('Alice')).toBeInTheDocument();
  });

  it('renders workload rows with estimates and next due dates', () => {
    render(
      <WidgetChart
        widget={widget({
          kind: 'workload',
          title: 'Workload by assignee',
          workload: [
            {
              user_id: 1,
              display_name: 'Alice',
              open_tasks: 3,
              estimate_total: 8,
              overdue_tasks: 1,
              next_due_date: '2026-01-05',
              weekly_capacity: 5,
              capacity_total: 5,
              over_capacity: true,
            },
          ],
        })}
      />,
    );
    expect(screen.getByRole('table', { name: 'Open workload by assignee' })).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: /Alice/ })).toBeInTheDocument();
    expect(screen.getByText('2026-01-05')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Estimate' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Capacity' })).toBeInTheDocument();
    expect(screen.getByText('Over capacity')).toBeInTheDocument();
  });

  it('renders a goal progress widget', () => {
    render(
      <WidgetChart
        widget={widget({
          kind: 'goal',
          title: 'Goal progress',
          total: 40,
          goal: {
            id: 5,
            workspace_id: 1,
            title: 'Retention',
            description: null,
            kind: 'objective',
            parent_goal_id: null,
            owner_id: 1,
            owner_display_name: 'Alice Admin',
            status: 'on_track',
            progress_mode: 'projects',
            progress: 40,
            progress_total: 5,
            progress_completed: 2,
            linked_project_count: 1,
            linked_task_count: 0,
            can_write: true,
            version: 1,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        })}
      />,
    );
    expect(screen.getByText('Retention')).toBeInTheDocument();
    expect(screen.getByRole('meter', { name: /Progress/ })).toBeInTheDocument();
    expect(screen.getByText(/2 of 5 task/)).toBeInTheDocument();
    expect(screen.getByRole('meter', { name: /Progress/ })).toHaveAttribute('aria-valuenow', '40');
    expect(screen.getByText('40 / 100')).toBeInTheDocument();
  });

  it('renders a portfolio health widget and its unavailable fallback', () => {
    const { rerender } = render(
      <WidgetChart
        widget={widget({
          kind: 'portfolio',
          title: 'Portfolio health',
          total: 75,
          portfolio: {
            id: 4,
            workspace_id: 1,
            name: 'Core',
            description: null,
            owner_id: 1,
            owner_display_name: 'Alice Admin',
            health: 'at_risk',
            project_count: 1,
            task_count: 4,
            completed_tasks: 3,
            open_tasks: 1,
            overdue_tasks: 1,
            completion_percent: 75,
            can_write: true,
            version: 1,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        })}
      />,
    );
    expect(screen.getByText('Core')).toBeInTheDocument();
    expect(screen.getByText('At risk')).toBeInTheDocument();
    expect(screen.getByText('75 / 100')).toBeInTheDocument();
    rerender(
      <WidgetChart
        widget={widget({ kind: 'goal', title: 'Goal progress', total: null, goal: null })}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('This goal is no longer available.');
  });

  it('omits the estimate column when the widget disables estimates', () => {
    render(
      <WidgetChart
        widget={widget({
          kind: 'workload',
          title: 'Workload by assignee',
          workload: [
            {
              user_id: 1,
              display_name: 'Alice',
              open_tasks: 2,
              estimate_total: null,
              overdue_tasks: 0,
              next_due_date: null,
              over_capacity: false,
            },
          ],
        })}
      />,
    );
    expect(screen.queryByRole('columnheader', { name: 'Estimate' })).not.toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'Alice' })).toBeInTheDocument();
  });

  it('renders tracked time rows with hours and entry counts', () => {
    render(
      <WidgetChart
        widget={widget({
          kind: 'time',
          title: 'Tracked time',
          total: 5400,
          time: [
            { key: '1', label: 'Alice', total_seconds: 3600, entry_count: 2 },
            { key: '2', label: 'Bob', total_seconds: 1800, entry_count: 1 },
          ],
        })}
      />,
    );
    expect(screen.getByRole('table', { name: /Tracked time/ })).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'Alice' })).toBeInTheDocument();
    expect(screen.getByText('1.50h total')).toBeInTheDocument();
    expect(screen.getAllByText('1.00h').length).toBeGreaterThan(0);
  });
});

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
            },
          ],
        })}
      />,
    );
    expect(screen.getByRole('table', { name: 'Open workload by assignee' })).toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'Alice' })).toBeInTheDocument();
    expect(screen.getByText('2026-01-05')).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Estimate' })).toBeInTheDocument();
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
            },
          ],
        })}
      />,
    );
    expect(screen.queryByRole('columnheader', { name: 'Estimate' })).not.toBeInTheDocument();
    expect(screen.getByRole('rowheader', { name: 'Alice' })).toBeInTheDocument();
  });
});
